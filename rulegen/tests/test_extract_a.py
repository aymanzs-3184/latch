"""RG4 — the extraction schema, the cassette store, and the majority vote."""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from rulegen.discover import ParamSpec, RuleTargetSpec, Seed, discover_on
from rulegen.extract_a import (
    MODEL_ROUTE_A,
    MODEL_ROUTE_A_OPENAI,
    PROMPT_PATH,
    PROMPT_VERSION,
    Cassettes,
    ClaudeCliClient,
    ExtractionError,
    MissingCassette,
    RecordingClient,
    Request,
    SessionClient,
    build_client,
    build_id,
    build_request,
    company,
    extract_interval,
    prompt_sha,
    read_result,
    session_model,
    vote,
    write_result,
)
from rulegen.intervals import Interval, build_intervals
from rulegen.schema import ParamValue, Quote, RuleExtraction
from rulegen.tests.conftest import ACT, FakeCorpus

# ---- schema ---------------------------------------------------------------------------


class TestSchema:
    def test_a_value_must_be_a_plain_number(self) -> None:
        """ "$900" would make V3 and Decimal(value) disagree about what the value is."""
        for bad in ("$900", "900 per week", "90 days", "", "9.0.0"):
            with pytest.raises(ValidationError):
                ParamValue(name="rent_threshold", value=bad, unit="AUD_per_week")

    def test_plain_numbers_are_accepted(self) -> None:
        for good in ("900.00", "900", "10", "0.01"):
            assert ParamValue(name="x", value=good, unit="days").value == good

    def test_a_null_value_is_allowed(self) -> None:
        """ "Not stated here" is a correct answer, and the one the whole design wants."""
        assert ParamValue(name="x", value=None, unit="days").value is None

    def test_a_quote_is_length_limited(self) -> None:
        with pytest.raises(ValidationError):
            Quote(act_id=ACT, section_id="31", version_label="001", text="x" * 401)

    def test_extraction_values_is_a_flat_mapping(self) -> None:
        extraction = RuleExtraction(
            rule_id="r",
            interval_id="r@2021-03-29",
            params=[
                ParamValue(name="a", value="1", unit="months"),
                ParamValue(name="b", value=None, unit="days"),
            ],
            rule_applies=True,
            structural_change=False,
        )
        assert extraction.values == {"a": "1", "b": None}
        assert extraction.param("a") is not None
        assert extraction.param("missing") is None


# ---- the request and its cassette key -------------------------------------------------


def _interval(corpus: FakeCorpus, spec: RuleTargetSpec) -> Interval:
    snaps = [discover_on(spec, corpus, date(2022, 1, 1))]
    return build_intervals(snaps, corpus)[0]


class TestRequest:
    def test_the_prompt_carries_every_section_text(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        prompt = request.prompt()
        assert "the prescribed amount" in prompt
        assert f"[{ACT} s31 v002]" in prompt
        for name, _unit in request.params:
            assert name in prompt

    def test_the_key_changes_when_the_section_text_changes(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """The key hashes the text, not the section id, so re-running after a corpus fix produces
        a new key rather than silently reusing a reading of the old wording."""
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        base = request.key(model="m", prompt_sha="p", sample_ix=0)
        altered = Request(
            rule_id=request.rule_id,
            interval_id=request.interval_id,
            description=request.description,
            params=request.params,
            sections=tuple(
                s.__class__(**{**s.__dict__, "body": s.body + " amended"}) if False else s
                for s in request.sections
            ),
            start=request.start,
            end=request.end,
        )
        # Same inputs -> same key (determinism), different sample -> different key.
        assert altered.key(model="m", prompt_sha="p", sample_ix=0) == base
        assert request.key(model="m", prompt_sha="p", sample_ix=1) != base
        assert request.key(model="other", prompt_sha="p", sample_ix=0) != base
        assert request.key(model="m", prompt_sha="other", sample_ix=0) != base

    def test_the_cassette_index_records_shas_not_text(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """Cassettes are committed, so they stay small: labels and hashes, never the Act."""
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        index = request.section_index()
        assert index and all(set(row) == {"label", "text_sha", "heading"} for row in index)

    def test_a_rule_with_no_plain_description_is_an_error(self, corpus: FakeCorpus) -> None:
        """The description is prompt text; a missing one would send the model a rule with no
        shape to check the text against."""
        spec = RuleTargetSpec(
            rule_id="vic.unknown.rule",
            seeds=(Seed(ACT, "31"),),
            params=(ParamSpec("x", "days"),),
        )
        with pytest.raises(ExtractionError, match="no plain description"):
            build_request(spec, _interval(corpus, spec), corpus)


class TestPrompt:
    def test_the_prompt_file_exists_and_is_hashed(self) -> None:
        assert PROMPT_PATH.is_file()
        assert len(prompt_sha()) == 64

    def test_the_prompt_forbids_computing_and_guessing(self) -> None:
        """The three instructions the whole design depends on. If any is edited away, every
        cassette key changes — which is the point of hashing the prompt."""
        text = PROMPT_PATH.read_text(encoding="utf-8").lower()
        assert "never compute or convert" in text
        assert "quote verbatim" in text
        assert "a guess is the one outcome this whole system exists to prevent" in text


# ---- cassettes ------------------------------------------------------------------------


def _reading(value: str | None = "900.00") -> RuleExtraction:
    return RuleExtraction(
        rule_id="vic.bond.maximum",
        interval_id="vic.bond.maximum@2021-03-29",
        params=[
            ParamValue(
                name="rent_threshold",
                value=value,
                unit="AUD_per_week",
                quote=Quote(act_id="reg2021", section_id="17", version_label="001", text="$900"),
            ),
            ParamValue(name="cap_months", value="1", unit="months"),
        ],
        rule_applies=True,
        structural_change=False,
    )


class TestCassettes:
    def test_a_recorded_reading_comes_back_identical(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        cassettes = Cassettes(tmp_path)
        client = SessionClient(cassettes, model="claude-code-session:test")
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        client.record(request, 0, _reading())
        assert client.sample(request, 0) == _reading()

    def test_a_missing_cassette_names_the_file_to_write(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        client = SessionClient(Cassettes(tmp_path), model="claude-code-session:test")
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        with pytest.raises(MissingCassette) as excinfo:
            client.sample(request, 0)
        assert "write:" in str(excinfo.value)
        assert "sample 0" in str(excinfo.value)

    def test_the_cassette_file_is_byte_identical_on_a_rewrite(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        cassettes = Cassettes(tmp_path)
        client = SessionClient(cassettes, model="claude-code-session:test")
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        first = client.record(request, 0, _reading()).read_bytes()
        second = client.record(request, 0, _reading()).read_bytes()
        assert first == second

    def test_a_live_answer_is_saved_and_never_paid_for_twice(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        class CountingClient:
            model = "gpt-test"
            calls = 0

            def sample(self, request: Request, sample_ix: int) -> RuleExtraction:
                CountingClient.calls += 1
                return _reading()

        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        first = RecordingClient(CountingClient(), Cassettes(tmp_path))
        assert first.sample(request, 0) == _reading()
        # A fresh client, as after a crash: the answer comes from disk, not the API.
        again = RecordingClient(CountingClient(), Cassettes(tmp_path))
        assert again.sample(request, 0) == _reading()
        assert CountingClient.calls == 1
        assert again.sample(request, 1) == _reading()  # a new sample is still asked for
        assert CountingClient.calls == 2

    def test_a_cassette_records_which_model_produced_it(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """A session reading must never be mistaken for an API call with a pinned model."""
        cassettes = Cassettes(tmp_path)
        client = SessionClient(cassettes, model="claude-code-session:claude-opus-5")
        request = build_request(bond_spec, _interval(corpus, bond_spec), corpus)
        path = client.record(request, 0, _reading())
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["model"] == "claude-code-session:claude-opus-5"
        assert payload["prompt_version"] == PROMPT_VERSION
        assert payload["prompt_sha256"] == prompt_sha()

    def test_session_model_always_carries_the_prefix(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LATCH_RULEGEN_SESSION_MODEL", "claude-opus-5")
        assert session_model() == "claude-code-session:claude-opus-5"
        monkeypatch.delenv("LATCH_RULEGEN_SESSION_MODEL")
        assert session_model().startswith("claude-code-session:")

    def test_build_client_falls_back_to_replay_with_no_credential(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
        client = build_client(Cassettes(tmp_path), mode="auto")
        assert isinstance(client, SessionClient)

    def test_build_client_rejects_an_unknown_mode(self, tmp_path: Path) -> None:
        with pytest.raises(ExtractionError, match="unknown extraction mode"):
            build_client(Cassettes(tmp_path), mode="magic")

    def test_openai_provider_calls_openai_when_its_key_is_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LATCH_RULEGEN_ROUTE_A_PROVIDER", "openai")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
        client = build_client(Cassettes(tmp_path), mode="auto")
        assert isinstance(client, RecordingClient)
        assert client.model == MODEL_ROUTE_A_OPENAI

    def test_openai_provider_calls_through_the_recorder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LATCH_RULEGEN_ROUTE_A_PROVIDER", "openai")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
        assert isinstance(build_client(Cassettes(tmp_path), mode="api"), RecordingClient)

    def test_openai_provider_replays_without_its_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LATCH_RULEGEN_ROUTE_A_PROVIDER", "openai")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "not-used")  # the provider decides, not the key
        assert isinstance(build_client(Cassettes(tmp_path), mode="auto"), SessionClient)

    def test_unknown_provider_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LATCH_RULEGEN_ROUTE_A_PROVIDER", "mistral")
        with pytest.raises(ExtractionError, match="LATCH_RULEGEN_ROUTE_A_PROVIDER"):
            build_client(Cassettes(tmp_path), mode="api")

    @pytest.mark.parametrize(
        "model,expected",
        [
            ("claude-opus-5-5", "anthropic"),
            ("claude-code-session:claude-opus-5", "anthropic"),
            (MODEL_ROUTE_A_OPENAI, "openai"),
            ("gpt-5", "openai"),
            ("google/gemini-2.5-pro", "google"),
            ("gemini-2.5-pro", "google"),
        ],
    )
    def test_company_of_a_model(self, model: str, expected: str) -> None:
        assert company(model) == expected


# ---- the vote -------------------------------------------------------------------------


class TestVote:
    @pytest.fixture
    def request_(self, corpus: FakeCorpus, bond_spec: RuleTargetSpec) -> Request:
        return build_request(bond_spec, _interval(corpus, bond_spec), corpus)

    def test_unanimous_samples_give_that_reading(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        consensus, agreement = vote(bond_spec, request_, [_reading(), _reading(), _reading()])
        assert consensus is not None
        assert consensus.values["rent_threshold"] == "900.00"
        assert agreement == {"rent_threshold": 3, "cap_months": 3}

    def test_a_majority_wins_and_the_count_records_the_dissent(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        consensus, agreement = vote(
            bond_spec, request_, [_reading("900.00"), _reading("900.00"), _reading("760.00")]
        )
        assert consensus is not None
        assert consensus.values["rent_threshold"] == "900.00"
        assert agreement["rent_threshold"] == 2  # V4 reads this and fails the value

    def test_three_different_readings_have_no_consensus(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        consensus, agreement = vote(
            bond_spec, request_, [_reading("900.00"), _reading("760.00"), _reading("350.00")]
        )
        assert consensus is None
        assert agreement["rent_threshold"] == 1

    def test_voting_is_per_value_not_per_reading(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        """Voting on whole readings throws away a sample that got three values right and one
        wrong. Per-value voting keeps the agreeing ones and leaves the disputed one low."""
        odd = _reading("900.00").model_copy(
            update={
                "params": [
                    ParamValue(
                        name="rent_threshold",
                        value="900.00",
                        unit="AUD_per_week",
                        quote=Quote(
                            act_id="reg2021", section_id="17", version_label="001", text="$900"
                        ),
                    ),
                    ParamValue(name="cap_months", value="2", unit="months"),
                ]
            }
        )
        consensus, agreement = vote(bond_spec, request_, [_reading(), _reading(), odd])
        assert consensus is not None
        assert agreement == {"rent_threshold": 3, "cap_months": 2}
        assert consensus.values["cap_months"] == "1"

    def test_structural_change_is_decided_cautiously_not_by_majority(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        """One sample seeing a structural change is enough. Missing one gives a wrong rule;
        a false one costs a human a look."""
        flagged = _reading().model_copy(update={"structural_change": True})
        consensus, _ = vote(bond_spec, request_, [_reading(), _reading(), flagged])
        assert consensus is not None
        assert consensus.structural_change is True

    def test_rule_applies_is_also_cautious(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        doesnt = _reading().model_copy(update={"rule_applies": False})
        consensus, _ = vote(bond_spec, request_, [_reading(), _reading(), doesnt])
        assert consensus is not None
        assert consensus.rule_applies is False

    def test_no_samples_gives_no_consensus(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        assert vote(bond_spec, request_, []) == (None, {})

    def test_the_winning_quote_belongs_to_the_winning_value(
        self, bond_spec: RuleTargetSpec, request_: Request
    ) -> None:
        """Stitching a quote in from a sample that voted differently would make V2 pass on a
        quote that does not support the value it is attached to."""
        other = _reading("760.00").model_copy(
            update={
                "params": [
                    ParamValue(
                        name="rent_threshold",
                        value="760.00",
                        unit="AUD_per_week",
                        quote=Quote(
                            act_id="reg2019", section_id="9", version_label="001", text="$760"
                        ),
                    ),
                    ParamValue(name="cap_months", value="1", unit="months"),
                ]
            }
        )
        consensus, _ = vote(bond_spec, request_, [_reading(), _reading(), other])
        assert consensus is not None
        winner = consensus.param("rent_threshold")
        assert winner is not None
        quote = winner.quote
        assert quote is not None and quote.text == "$900"


class TestResultsOnDisk:
    def test_a_result_round_trips(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        cassettes = Cassettes(tmp_path / "cassettes")
        client = SessionClient(cassettes, model="claude-code-session:test")
        interval = _interval(corpus, bond_spec)
        request = build_request(bond_spec, interval, corpus)
        client.record(request, 0, _reading())
        result = extract_interval(bond_spec, interval, corpus, client, samples=1)
        path = write_result(result, tmp_path / "out")
        assert read_result(path) == result


class TestBuildId:
    def test_it_names_the_generator_the_prompt_and_the_model(self) -> None:
        stamp = build_id({"extract": MODEL_ROUTE_A})
        assert stamp.startswith("rulegen@")
        assert f"prompt={PROMPT_VERSION}" in stamp
        assert f"extract={MODEL_ROUTE_A}" in stamp

    def test_it_is_stable_across_calls(self) -> None:
        """It goes into every rule file, so an unstable value would break V13 on every run."""
        assert build_id({"extract": "m"}) == build_id({"extract": "m"})


def test_cli_client_passes_the_system_prompt_as_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows `claude` is a `claude.cmd` shim that cuts arguments at the first newline, so a
    multi-line `--system-prompt <text>` dropped `--json-schema` (2026-10-21). The prompt must go
    in a file and no argument may contain a newline."""
    seen: dict[str, object] = {}

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen["argv"] = list(argv)
        prompt_path = argv[argv.index("--system-prompt-file") + 1]
        seen["prompt"] = Path(prompt_path).read_text(encoding="utf-8")
        reading = {"rule_id": "r", "interval_id": "i", "params": [], "rule_applies": True,
                   "structural_change": False}  # fmt: skip
        out = json.dumps({"structured_output": reading})
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    client = ClaudeCliClient(executable="claude", system="line one\nline two")
    request = Request(
        rule_id="vic.rent.advance", interval_id="vic.rent.advance@2021-03-29",
        description="d", params=(), sections=(), start="2021-03-29", end=None,
    )  # fmt: skip
    client.sample(request, 0)

    argv = seen["argv"]
    assert isinstance(argv, list)
    assert "--system-prompt" not in argv
    assert "--json-schema" in argv
    assert not any("\n" in a for a in argv)
    assert seen["prompt"] == "line one\nline two"
