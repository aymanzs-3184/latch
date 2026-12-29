"""Phase 4 (RG7-RG9): route B, route C, V6, V7, V9, V10, V14, the status rules, the
independent answer key, the committed-pack verify and the legal-review block.

Every check gets a plausible wrong answer and must catch it ("has failed once", tests.md), and
the independence tests make sure route B cannot quietly become an echo of route A.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest

from latch.rules.constants import PENDING_LEGAL_REVIEW
from rulegen import extract_a, extract_b, independent, report, secondary
from rulegen.compile import RuleVersion, build_versions, status_for
from rulegen.discover import RuleTargetSpec, Target
from rulegen.extract_b import (
    CassettesB,
    LangExtractClient,
    MissingCassetteB,
    ReplayClientB,
    RequestB,
    RouteBError,
    Span,
    build_client_b,
    reading_from_spans,
)
from rulegen.intervals import Boundary, Interval
from rulegen.schema import ParamValue, Quote, RouteResult, RuleExtraction
from rulegen.secondary import SecondaryReading, SecondarySource
from rulegen.tests.conftest import ACT, REG_NEW, FakeCorpus
from rulegen.verify import (
    REQUIRED_FOR_VERIFIED,
    CheckResult,
    CheckSet,
    coherence,
    entailment,
    golden,
    mutate,
    text_copies,
)
from rulegen.verify import secondary as v6
from rulegen.verify.committed import commencements, verify_committed
from rulegen.verify.formal import check_loads

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "latch" / "rules" / "pack"
GOLDEN = ROOT / "latch" / "rules" / "tests" / "golden" / "generated"
VERSIONS = ROOT / "latch" / "legal" / "data" / "versions.json"


# ---- helpers ----------------------------------------------------------------------------


def interval(start: str, end: str | None, targets: tuple[tuple[str, str, str], ...]) -> Interval:
    return Interval(
        rule_id="vic.bond.maximum",
        interval_id=f"vic.bond.maximum@{start}",
        start=date.fromisoformat(start),
        end=date.fromisoformat(end) if end else None,
        targets=tuple(
            Target(act_id=a, section_id=s, version_label=v, text_sha="a" * 64, via=("seed",))
            for a, s, v in targets
        ),
        boundary=Boundary(act_id=ACT, version_no=1, version_label="001"),
        dates=(date.fromisoformat(start),),
        renumbered={},
        missing_seeds=(),
        unexpected_candidates=(),
    )


def reading(
    iid: str, threshold: str | None, quote: Quote | None, *, route: str = "a", model: str = "m"
) -> RouteResult:
    extraction = RuleExtraction(
        rule_id="vic.bond.maximum",
        interval_id=iid,
        params=[
            ParamValue(name="rent_threshold", value=threshold, unit="AUD_per_week", quote=quote)
        ],
        rule_applies=threshold is not None,
        structural_change=False,
    )
    return RouteResult(
        route=route,
        rule_id="vic.bond.maximum",
        interval_id=iid,
        model=model,
        prompt_version="p",
        samples=[extraction],
        consensus=extraction,
        agreement={"rent_threshold": 1},
    )


def request_for(corpus: FakeCorpus, spec: RuleTargetSpec) -> RequestB:
    iv = interval("2021-03-29", None, ((ACT, "31", "002"), (REG_NEW, "17", "001")))
    return extract_b.build_request_b(spec, iv, corpus)


def span_for(request: RequestB, cls: str, text: str, value: str) -> Span:
    doc = request.document()
    start = doc.index(text)
    return Span(cls, text, value, start, start + len(text))


# ---- route B -----------------------------------------------------------------------------


class TestRouteB:
    def test_an_exactly_aligned_span_becomes_a_grounded_value(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = request_for(corpus, bond_spec)
        got = reading_from_spans(
            req,
            [span_for(req, "rent_threshold", "the prescribed amount is $900", "900.00")],
            model="gemini-x",
        )
        p = got.extraction.param("rent_threshold")
        assert p is not None and p.value == "900.00"
        assert p.quote is not None and (p.quote.act_id, p.quote.section_id) == (REG_NEW, "17")
        [g] = got.grounding
        block = next(b for _l, s, b in req.blocks() if s.act_id == REG_NEW)
        assert block[g.start : g.end] == "the prescribed amount is $900"

    def test_a_misaligned_span_is_discarded_not_trusted(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """LangExtract can return fuzzy alignments; a value whose span is not the text verbatim
        has no grounding and must not count."""
        req = request_for(corpus, bond_spec)
        bad = Span("rent_threshold", "the prescribed amount is $950", "950.00", 0, 29)
        got = reading_from_spans(req, [bad], model="m")
        assert got.extraction.values["rent_threshold"] is None
        assert "did not align" in got.extraction.notes

    def test_two_disagreeing_spans_abstain(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = request_for(corpus, bond_spec)
        spans = [
            span_for(req, "rent_threshold", "the prescribed amount is $900", "900.00"),
            span_for(req, "rent_threshold", "the prescribed amount is $900", "90.00"),
        ]
        got = reading_from_spans(req, spans, model="m")
        assert got.extraction.values["rent_threshold"] is None

    def test_a_non_numeric_value_is_discarded(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = request_for(corpus, bond_spec)
        got = reading_from_spans(
            req,
            [span_for(req, "rent_threshold", "the prescribed amount is $900", "$900")],
            model="m",
        )
        assert got.extraction.values["rent_threshold"] is None

    def test_a_structural_span_sets_the_flag(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = request_for(corpus, bond_spec)
        got = reading_from_spans(
            req,
            [span_for(req, "structural_change", "unless an order is in force", "")],
            model="m",
        )
        assert got.extraction.structural_change

    def test_replay_without_a_cassette_raises(
        self, tmp_path: Path, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        with pytest.raises(MissingCassetteB):
            ReplayClientB(CassettesB(tmp_path), model="gemini-x").read(
                request_for(corpus, bond_spec)
            )

    def test_live_records_once_then_replays(
        self,
        tmp_path: Path,
        corpus: FakeCorpus,
        bond_spec: RuleTargetSpec,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        req = request_for(corpus, bond_spec)
        calls: list[int] = []

        def fake(request: RequestB, *, model: str, api_key: str) -> list[Span]:
            calls.append(1)
            return [span_for(request, "rent_threshold", "the prescribed amount is $900", "900.00")]

        monkeypatch.setattr(extract_b, "_call_langextract", fake)
        live = LangExtractClient(CassettesB(tmp_path), model="gemini-x", api_key="k")
        first = live.read(req)
        again = ReplayClientB(CassettesB(tmp_path), model="gemini-x").read(req)
        assert first == again and calls == [1]

    def test_a_failing_model_is_a_route_b_error_and_is_not_called_again(
        self,
        tmp_path: Path,
        corpus: FakeCorpus,
        bond_spec: RuleTargetSpec,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Found on the first live run (2026-10-05): a rejected key raised the SDK's own error
        straight through `rulegen all`. A model outage must leave V5 inconclusive, not crash."""

        class ProviderError(Exception):
            code = 400
            status = "INVALID_ARGUMENT"

        calls: list[int] = []

        def fake(request: RequestB, *, model: str, api_key: str) -> list[Span]:
            calls.append(1)
            raise RuntimeError("wrapped") from ProviderError("API key not valid")

        monkeypatch.setattr(extract_b, "_call_langextract", fake)
        live = LangExtractClient(CassettesB(tmp_path), model="gemini-x", api_key="secret-key")
        req = request_for(corpus, bond_spec)
        with pytest.raises(RouteBError) as first:
            live.read(req)
        with pytest.raises(RouteBError):
            live.read(req)
        assert calls == [1]
        assert "code=400" in str(first.value) and "INVALID_ARGUMENT" in str(first.value)
        assert "secret-key" not in str(first.value)

    def test_the_output_schema_allows_every_param_of_the_rule(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """Found on the first full live run (2026-10-05): a schema derived from the few-shot
        examples allowed only the classes the examples use, so a rule whose param the examples
        never name (cap_months, min_months_between, lodge_within_business_days) read None."""
        req = request_for(corpus, bond_spec)
        variants = req.output_schema()["properties"]["extractions"]["items"]["anyOf"]
        allowed = {name for v in variants for name in v["required"] if "_attributes" not in name}
        assert allowed == {"rent_threshold", "cap_months", "structural_change"}
        assert "cap_weeks" not in allowed  # the examples' fictional class is not offered

    def test_the_mechanism_is_part_of_the_cassette_key(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Readings recorded under the example-derived schema must not replay as current."""
        req = request_for(corpus, bond_spec)
        before = req.key(model="m")
        monkeypatch.setattr(extract_b, "MECHANISM_B", "something-else")
        assert req.key(model="m") != before

    @pytest.mark.parametrize(
        "case",
        [
            ((429, None), 2, True),  # rate limited once, then answered
            ((503, 429, None), 3, True),
            ((429, 429, 429, 429), 4, False),  # three retries, then give up
            ((400,), 1, False),  # a rejected key is not retried
        ],
    )
    def test_transient_errors_are_retried_and_others_are_not(
        self,
        tmp_path: Path,
        corpus: FakeCorpus,
        bond_spec: RuleTargetSpec,
        monkeypatch: pytest.MonkeyPatch,
        case: tuple[tuple[int | None, ...], int, bool],
    ) -> None:
        """A 429 during route C stopped every later call in the first live run."""
        statuses, calls, ok = case

        class ProviderError(Exception):
            def __init__(self, status: int) -> None:
                super().__init__("provider error")
                self.status_code = status

        made: list[int] = []
        script = iter(statuses)

        def fake(request: RequestB, *, model: str, api_key: str) -> list[Span]:
            made.append(1)
            status = next(script)
            if status is not None:
                raise RuntimeError("wrapped") from ProviderError(status)
            return [span_for(request, "rent_threshold", "the prescribed amount is $900", "900.00")]

        monkeypatch.setattr(extract_b, "_call_langextract", fake)
        live = LangExtractClient(CassettesB(tmp_path), model="gemini-x", api_key="k")
        pauses: list[float] = []
        live._sleep = pauses.append  # no real waiting in tests
        req = request_for(corpus, bond_spec)
        if ok:
            assert live.read(req).extraction is not None
        else:
            with pytest.raises(RouteBError):
                live.read(req)
        assert len(made) == calls
        assert pauses == list(extract_b.RETRY_PAUSES_S[: calls - 1])

    @pytest.mark.parametrize(
        ("error", "retried"),
        [
            (ConnectionResetError("peer reset"), True),  # no HTTP answer at all: retry
            (TimeoutError("read timed out"), True),
            (ValueError("bad argument"), False),  # a bug or bad config is not transient
        ],
    )
    def test_an_error_without_a_status_is_retried_unless_it_is_a_programming_error(
        self, error: Exception, retried: bool
    ) -> None:
        """The second live run (2026-10-05) stopped on a status-less InferenceRuntimeError."""
        wrapped = RuntimeError("InferenceRuntimeError")
        wrapped.__cause__ = error
        assert extract_b._transient(wrapped) is retried

    @pytest.mark.parametrize(
        ("env", "expected"),
        [
            ({"OPENROUTER_API_KEY": "sk-or-v1-abc"}, extract_b.MODEL_OPENROUTER),
            # An OpenRouter key in GEMINI_API_KEY: Google rejects it (400 API_KEY_INVALID).
            ({"GEMINI_API_KEY": "sk-or-v1-abc"}, extract_b.MODEL_OPENROUTER),
            ({"GEMINI_API_KEY": "AIzaSyExample"}, extract_b.MODEL_GEMINI),
            ({"OPENAI_API_KEY": "sk-proj-abc"}, extract_b.MODEL_OPENAI),
        ],
    )
    def test_each_key_routes_to_its_provider(
        self, env: dict[str, str], expected: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for k in (
            "OPENROUTER_API_KEY",
            "GEMINI_API_KEY",
            "LANGEXTRACT_API_KEY",
            "OPENAI_API_KEY",
            "LATCH_RULEGEN_ROUTE_B_MODEL",
        ):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert extract_b.credential() == (expected, next(iter(env.values())))

    def test_replay_looks_for_the_model_the_cassettes_were_recorded_with(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CI has no key. If replay looked for a different model id than the one recorded, every
        committed cassette would be "missing" and V5 would silently go back to inconclusive."""
        for k in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "LANGEXTRACT_API_KEY", "OPENAI_API_KEY"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.delenv("LATCH_RULEGEN_ROUTE_B_MODEL", raising=False)
        client = build_client_b(CassettesB(tmp_path))
        assert client.model == extract_b.MODEL_RECORDED == extract_b.MODEL_OPENROUTER

    def test_auto_mode_picks_live_only_with_a_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for k in (
            "OPENROUTER_API_KEY",
            "GEMINI_API_KEY",
            "LANGEXTRACT_API_KEY",
            "OPENAI_API_KEY",
            "LATCH_RULEGEN_ROUTE_B_MODEL",
        ):
            monkeypatch.delenv(k, raising=False)
        assert isinstance(build_client_b(CassettesB(tmp_path)), ReplayClientB)
        monkeypatch.setenv("OPENAI_API_KEY", "x")
        client = build_client_b(CassettesB(tmp_path))
        assert isinstance(client, LangExtractClient) and client.model == extract_b.MODEL_OPENAI


class TestRouteBIsIndependent:
    def test_route_b_never_imports_route_a(self) -> None:
        tree = ast.parse(Path(extract_b.__file__).read_text(encoding="utf-8"))
        imported = {
            n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
        } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert "rulegen.extract_a" not in imported and "rulegen.compile" not in imported

    def test_the_descriptions_and_prompts_are_worded_differently(self) -> None:
        for rule_id, text in extract_a.RULE_DESCRIPTIONS.items():
            assert extract_b.DESCRIPTIONS_B[rule_id] != text
        assert extract_b.PROMPT_PATH_B.read_text(encoding="utf-8") != (
            extract_a.PROMPT_PATH.read_text(encoding="utf-8")
        )

    def test_no_few_shot_example_carries_a_real_value(self) -> None:
        """The examples are about a fictional Act; none of their numbers is in the pack."""
        real = {"1", "6", "10", "12", "60", "90", "350.00", "760.00", "900.00"}
        for example in extract_b.examples_b():
            assert "rta1997vic" not in example["text"]
            assert not {e["value"] for e in example["extractions"]} & real

    def test_route_c_has_its_own_cassette_key(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        req = request_for(corpus, bond_spec)
        other = dataclasses.replace(req, prompt_path=secondary.PROMPT_PATH_C)
        assert req.key(model="m") != other.key(model="m")


# ---- route C -----------------------------------------------------------------------------


CAV_ROBOTS = "﻿# all\nUser-agent: *\t\nDisallow: /Admin/\nCrawl-delay: 5\t\nVisit-time: 0300-0845\n"


def _client(pages: dict[str, tuple[int, str]], hits: list[str]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.path)
        status, body = pages.get(request.url.path, (404, ""))
        return httpx.Response(status, text=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


SRC = SecondarySource("cav_bond", "CAV", "https://cav.example/bond", ("vic.bond.maximum",))


class TestRouteC:
    def test_politeness_reads_visit_time_and_crawl_delay(self) -> None:
        p = secondary.politeness(CAV_ROBOTS)
        assert p.window is not None and p.window[0].hour == 3 and p.delay_s == 5.0

    def test_outside_the_visit_window_only_robots_is_fetched(self, tmp_path: Path) -> None:
        hits: list[str] = []
        client = _client({"/robots.txt": (200, CAV_ROBOTS), "/bond": (200, "<p>x</p>")}, hits)
        out = secondary.snapshot(
            SRC, now=datetime(2026, 10, 3, 12, 58, tzinfo=UTC), out_dir=tmp_path, client=client
        )
        assert isinstance(out, str) and "Visit-time" in out
        assert hits == ["/robots.txt"]

    def test_inside_the_window_a_dated_snapshot_with_its_sha_is_kept(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("rulegen.acquire.Fetcher.allowed", lambda self, url: True)
        monkeypatch.setattr("rulegen.acquire.time.sleep", lambda s: None)
        hits: list[str] = []
        html = "<main><nav>menu</nav><p>Bond: no more than one month's rent.</p></main>"
        client = _client({"/robots.txt": (200, CAV_ROBOTS), "/bond": (200, html)}, hits)
        snap = secondary.snapshot(
            SRC, now=datetime(2026, 10, 4, 4, 0, tzinfo=UTC), out_dir=tmp_path, client=client
        )
        assert not isinstance(snap, str)
        assert snap.html_path.name == "2026-10-04.html"
        latest = secondary.latest("cav_bond", tmp_path)
        assert latest is not None and latest.sha256 == snap.sha256
        text = secondary.page_text(snap.html_path.read_bytes())
        assert "one month's rent" in text and "menu" not in text

    def test_a_tampered_snapshot_is_not_used(self, tmp_path: Path) -> None:
        folder = tmp_path / "cav_bond"
        folder.mkdir()
        (folder / "2026-10-04.html").write_text("changed", encoding="utf-8")
        (folder / "2026-10-04.json").write_text(
            json.dumps({"url": "u", "fetched_at": "2026-10-04T04:00:00+00:00", "sha256": "0" * 64}),
            encoding="utf-8",
        )
        assert secondary.latest("cav_bond", tmp_path) is None

    def test_no_url_is_a_reason_not_a_reading(
        self, tmp_path: Path, bond_spec: RuleTargetSpec
    ) -> None:
        spec = dataclasses.replace(bond_spec, secondary=("cav_bond",))
        src = SecondarySource("cav_bond", "CAV", None, ("vic.bond.maximum",))
        [r] = secondary.read_current(
            spec, [src], ReplayClientB(CassettesB(tmp_path), model="m"), snapshot_dir=tmp_path
        )
        assert r.reading is None and r.reason == "no URL recorded"


# ---- V6 ----------------------------------------------------------------------------------


def _ext(value: str | None, name: str = "rent_threshold") -> RuleExtraction:
    return RuleExtraction(
        rule_id="vic.bond.maximum",
        interval_id="x",
        params=[
            ParamValue(
                name=name,
                value=value,
                unit="AUD_per_week",
                quote=Quote(
                    act_id=REG_NEW,
                    section_id="17",
                    version_label="001",
                    text="the prescribed amount is $900",
                )
                if value
                else None,
            )
        ],
        rule_applies=True,
        structural_change=False,
    )


def _c(value: str | None) -> SecondaryReading:
    rb = extract_b.RouteBReading(
        extraction=_ext(value), grounding=[], model="m", prompt_version="secondary_v1"
    )
    return SecondaryReading("cav_bond", "2026-10-04", rb, "")


class TestV6:
    def test_agreement_passes(self) -> None:
        [r] = v6.check(_ext("900.00"), [_c("900.00")], current=True)
        assert r.outcome == "passed"

    def test_disagreement_fails_naming_the_source(self) -> None:
        """A stale corpus: the guidance already shows a new figure the pack does not."""
        [r] = v6.check(_ext("900.00"), [_c("950.00")], current=True)
        assert r.outcome == "failed" and "cav_bond" in r.detail

    def test_no_reading_is_inconclusive(self) -> None:
        [r] = v6.check(
            _ext("900.00"), [SecondaryReading("cav_bond", None, None, "no URL")], current=True
        )
        assert r.outcome == "inconclusive" and "no URL" in r.detail

    def test_a_historical_version_is_not_applicable(self) -> None:
        [r] = v6.check(_ext("350.00"), [_c("900.00")], current=False)
        assert r.outcome == "not_applicable"


class TestIndependentGuidanceLabel:
    def test_guidance_agreeing_and_disagreeing_with_route_b(self) -> None:
        assert independent._guidance({"rent_threshold": "900.00"}, [_c("900.00")]) == {
            "rent_threshold": "agree"
        }
        assert independent._guidance({"rent_threshold": "900.00"}, [_c("950.00")]) == {
            "rent_threshold": "disagree"
        }

    def test_no_route_b_value_is_unchecked_not_disagree(self) -> None:
        """Found 2026-10-05: route B abstained (None) and the guidance said 900, which was
        labelled "disagree" — as if the official guidance contradicted the law."""
        assert independent._guidance({"rent_threshold": None}, [_c("900.00")]) == {
            "rent_threshold": "unchecked"
        }


# ---- V7 ----------------------------------------------------------------------------------


class TestV7:
    def _copy(self, root: Path, text: str) -> None:
        path = text_copies.copy_path(REG_NEW, "17", "001", root)
        path.parent.mkdir(parents=True)
        path.write_text("https://www.austlii.edu.au/...\n" + text, encoding="utf-8")

    def test_no_copy_is_inconclusive_and_names_the_file(
        self, tmp_path: Path, corpus: FakeCorpus
    ) -> None:
        [r] = text_copies.check(_ext("900.00"), corpus, root=tmp_path)
        assert r.outcome == "inconclusive" and "s17.v001.txt" in r.detail

    def test_a_matching_copy_with_interleaved_notes_passes(
        self, tmp_path: Path, corpus: FakeCorpus
    ) -> None:
        self._copy(
            tmp_path,
            "17 Amount of rent\nFor the purposes of section 31(3) of the Act, "
            "the prescribed amount is $900.\nNote: reg. 17 amended by S.R. 1/2024",
        )
        [r] = text_copies.check(_ext("900.00"), corpus, root=tmp_path)
        assert r.outcome == "passed"

    def test_a_copy_missing_our_text_fails(self, tmp_path: Path, corpus: FakeCorpus) -> None:
        """Our parse has text AustLII does not: the parser merged in something foreign."""
        self._copy(tmp_path, "For the purposes of section 31(3) of the Act, the amount is $900.")
        [r] = text_copies.check(_ext("900.00"), corpus, root=tmp_path)
        assert r.outcome == "failed"


# ---- V9 ----------------------------------------------------------------------------------


def _versions(corpus: FakeCorpus, spec: RuleTargetSpec, second_quote: Quote) -> list[RuleVersion]:
    old = interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),))
    new = interval("2021-03-29", None, ((ACT, "31", "002"),))
    q_old = Quote(act_id=ACT, section_id="31", version_label="001", text="exceeds $350")
    extractions = {
        old.interval_id: reading(old.interval_id, "350.00", q_old),
        new.interval_id: reading(new.interval_id, "900.00", second_quote),
    }
    return build_versions(spec, [old, new], extractions, corpus, act_id=ACT)


class TestV9:
    def test_a_value_change_with_a_text_change_passes(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        q = Quote(act_id=REG_NEW, section_id="17", version_label="001", text="is $900")
        v1, v2 = _versions(corpus, bond_spec, q)
        assert [r.outcome for r in v1.checks.results if r.check == "V9"] == ["not_applicable"]
        [r] = [r for r in v2.checks.results if r.check == "V9"]
        assert r.outcome == "passed" and "changed on 2021-03-29" in r.detail

    def test_a_value_change_on_unchanged_text_fails(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        """s 33 reads the same in both versions; a 'new' value quoted from it is a misreading."""
        q = Quote(act_id=ACT, section_id="33", version_label="002", text="under section 31")
        _v1, v2 = _versions(corpus, bond_spec, q)
        [r] = [r for r in v2.checks.results if r.check == "V9"]
        assert r.outcome == "failed"

    def test_coherence_is_independent_of_order_of_call(
        self, corpus: FakeCorpus, bond_spec: RuleTargetSpec
    ) -> None:
        q = Quote(act_id=REG_NEW, section_id="17", version_label="001", text="is $900")
        versions = _versions(corpus, bond_spec, q)
        again = coherence.check(versions, corpus)
        assert [r.outcome for r in again[2]] == ["passed"]


# ---- V10 ---------------------------------------------------------------------------------


class FakeJudge:
    model = "fake-nli"

    def __init__(self, probs: dict[str, float]) -> None:
        self.probs = probs
        self.calls = 0

    def probabilities(self, premise: str, hypothesis: str) -> dict[str, float]:
        self.calls += 1
        return self.probs


class TestV10:
    def test_entailed_passes(self) -> None:
        judge = FakeJudge({"entailment": 0.93, "neutral": 0.05, "contradiction": 0.02})
        [r] = entailment.check(_ext("900.00"), judge)
        assert r.outcome == "passed" and "$900" in r.detail

    def test_a_quote_about_something_else_fails(self) -> None:
        """The quote exists and contains 900 but is about site agreements: neutral wins."""
        judge = FakeJudge({"entailment": 0.30, "neutral": 0.60, "contradiction": 0.10})
        [r] = entailment.check(_ext("900.00"), judge)
        assert r.outcome == "failed"

    def test_no_judge_is_inconclusive(self, tmp_path: Path) -> None:
        [r] = entailment.check(_ext("900.00"), entailment.CassetteJudge(None, tmp_path))
        assert r.outcome == "inconclusive"

    def test_a_judgment_is_recorded_and_replayed_offline(self, tmp_path: Path) -> None:
        live = FakeJudge({"entailment": 0.9, "neutral": 0.05, "contradiction": 0.05})
        live.model = entailment.NLI_MODEL
        entailment.check(_ext("900.00"), entailment.CassetteJudge(live, tmp_path))
        [r] = entailment.check(_ext("900.00"), entailment.CassetteJudge(None, tmp_path))
        assert r.outcome == "passed" and live.calls == 1


def _quote(act_id: str, label: str, section_id: str, text: str) -> Quote:
    return Quote(act_id=act_id, section_id=section_id, version_label=label, text=text)


class TestV10Premise:
    """The judge reads the quote's provision, not the bare quote."""

    def test_a_regulation_amount_is_read_with_the_act_subsection_it_fills_in(
        self, corpus: FakeCorpus
    ) -> None:
        quote = _quote(REG_NEW, "001", "17", "the prescribed amount is $900")
        text = entailment.premise(quote, corpus, date(2021, 3, 29), ACT)
        assert text == (
            "(3) Subsection (1) does not apply if the weekly rent exceeds the prescribed amount.\n"
            "Amount of rent for which maximum bond does not apply\n"
            "For the purposes of section 31(3) of the Act, the prescribed amount is $900."
        )

    def test_an_act_quote_is_read_in_its_own_subsection_only(self, corpus: FakeCorpus) -> None:
        quote = _quote(ACT, "002", "31", "rent payable for one month")
        text = entailment.premise(quote, corpus, date(2021, 3, 29), ACT)
        assert text.startswith("(1) A person must not accept a bond")
        assert "(3)" not in text

    def test_notes_penalties_and_elided_lines_are_left_out(self) -> None:
        body = (
            "(1) The bond must be lodged within 10 business days.\n"
            "Penalty: 150 penalty units.\nNote\nSee s 99.\n*****"
        )
        blocks = entailment._subsections(body)
        assert blocks == [("1", "(1) The bond must be lodged within 10 business days.")]

    def test_an_unfindable_quote_falls_back_to_the_bare_quote(self, corpus: FakeCorpus) -> None:
        quote = _quote(ACT, "002", "31", "text that is not in the section")
        assert entailment.premise(quote, corpus, date(2021, 3, 29), ACT) == quote.text

    def test_check_hands_the_premise_to_the_judge(self, corpus: FakeCorpus) -> None:
        seen: list[str] = []

        class Recording(FakeJudge):
            def probabilities(self, premise: str, hypothesis: str) -> dict[str, float]:
                seen.append(premise)
                return super().probabilities(premise, hypothesis)

        judge = Recording({"entailment": 0.9, "neutral": 0.05, "contradiction": 0.05})
        entailment.check(_ext("900.00"), judge, corpus=corpus, on=date(2021, 3, 29), act_id=ACT)
        assert seen[0].startswith("(3) Subsection (1) does not apply")


# ---- V14 and the status rules ---------------------------------------------------------------


@pytest.fixture
def pack_copy(tmp_path: Path) -> Path:
    target = tmp_path / "pack"
    shutil.copytree(PACK, target)
    return target


def _cases(pack_dir: Path) -> dict[str, list[golden.Case]]:
    _v1, pack = check_loads(pack_dir, evidence_root=ROOT)
    assert pack is not None
    return {str(r): golden.generate(pack, r) for r in sorted(pack.rules)}


def _commencements() -> set[date]:
    return commencements(VERSIONS)


class TestV14:
    def test_mutations_include_plus_one_and_the_neighbours_value(self, pack_copy: Path) -> None:
        labels = {m.label for m in mutate.mutations(pack_copy)}
        assert "vic.rent_increase.notice_period v3 min_notice_days 90->91" in labels
        assert "vic.rent_increase.notice_period v3 min_notice_days 90->60" in labels
        assert "vic.rent_increase.notice_period v3 effective_from 2025-11-25->2025-11-26" in labels

    def test_apply_changes_exactly_one_line(self, pack_copy: Path) -> None:
        m = next(x for x in mutate.mutations(pack_copy) if x.mutated == "60")
        before = (pack_copy / m.filename).read_text(encoding="utf-8").splitlines()
        mutate.apply(m, pack_copy)
        after = (pack_copy / m.filename).read_text(encoding="utf-8").splitlines()
        assert sum(a != b for a, b in zip(before, after, strict=True)) == 1

    def test_every_mutation_is_caught(self, pack_copy: Path) -> None:
        results = mutate.run(pack_copy, _cases(pack_copy), _commencements(), evidence_root=ROOT)
        flat = [r for rs in results.values() for r in rs]
        assert not [r for r in flat if r.outcome == "failed"]
        # With I-001 merged (Timeline.bond_lodged_date), bond lodgement's mutants are caught
        # too: every mutant dies (HANDOVER.md: "V14 should become 27/27").
        assert not [r for r in flat if r.outcome != "passed"]

    def test_toothless_checks_are_reported_as_failed(self, pack_copy: Path) -> None:
        """With only the date cases left, nothing exercises min_notice_days: the mutant
        survives a V12 that ran and passed, and V14 must say so."""
        cases = _cases(pack_copy)
        cases["vic.rent_increase.notice_period"] = [
            c
            for c in cases["vic.rent_increase.notice_period"]
            if "day" in c.name and "short" not in c.name and "exactly" not in c.name
        ]
        results = mutate.run(pack_copy, cases, _commencements(), evidence_root=ROOT)
        notice = [
            r
            for (rid, _v), rs in results.items()
            for r in rs
            if rid == "vic.rent_increase.notice_period" and r.param == "min_notice_days"
        ]
        assert notice and all(r.outcome == "failed" for r in notice)


class TestStatusRules:
    def _all(self) -> CheckSet:
        checks = CheckSet()
        for check in REQUIRED_FOR_VERIFIED:
            checks.add(CheckResult(check, check, "passed", param="p"))
        return checks

    def test_every_required_check_passing_verifies(self) -> None:
        assert status_for(self._all(), "p") == "machine_verified"

    def test_v6_not_applicable_still_verifies_a_historical_value(self) -> None:
        checks = CheckSet([r for r in self._all().results if r.check != "V6"])
        checks.add(CheckResult("V6", "V6", "not_applicable", param="p"))
        assert status_for(checks, "p") == "machine_verified"

    def test_v7_not_applicable_does_not(self) -> None:
        checks = CheckSet([r for r in self._all().results if r.check != "V7"])
        checks.add(CheckResult("V7", "V7", "not_applicable", param="p"))
        assert status_for(checks, "p") == PENDING_LEGAL_REVIEW

    def test_one_surviving_mutant_among_many_killed_blocks(self) -> None:
        checks = self._all()
        checks.add(CheckResult("V14", "V14", "failed", param="p"))
        assert status_for(checks, "p") == PENDING_LEGAL_REVIEW
        assert "V14:failed" in checks.blocking("p")

    def test_a_missing_check_blocks(self) -> None:
        checks = CheckSet([r for r in self._all().results if r.check != "V10"])
        assert "V10:not run" in checks.blocking("p")


# ---- the independent answer key -----------------------------------------------------------


class TestIndependent:
    def _ivs(self) -> list[Interval]:
        return [
            interval("2011-01-01", "2021-03-29", ((ACT, "31", "001"),)),
            interval("2021-03-29", "2024-01-01", ((REG_NEW, "17", "001"),)),
            interval("2024-01-01", None, ((REG_NEW, "17", "001"),)),
        ]

    def test_versions_are_merged_on_route_bs_own_values(self) -> None:
        ivs = self._ivs()
        b: dict[str, RouteResult | str] = {
            i.interval_id: reading(i.interval_id, v, None, route="b")
            for i, v in zip(ivs, ("350.00", "900.00", "900.00"), strict=True)
        }
        rules, missing = independent.build(
            {"vic.bond.maximum": ivs}, {"vic.bond.maximum": b}, {"vic.bond.maximum": [_c("900.00")]}
        )
        assert missing == {}
        v1, v2 = rules["vic.bond.maximum"]
        assert (v1["from"], v1["to"], v1["rent_threshold"]) == (
            "2011-01-01",
            "2021-03-29",
            "350.00",
        )
        assert (v2["from"], v2["to"], v2["rent_threshold"]) == ("2021-03-29", None, "900.00")
        assert v2["guidance"] == {"rent_threshold": "agree"}
        assert v1["tolerance"] == "10.00"  # pinned, labelled, identical to the template

    def test_a_gap_in_route_b_leaves_the_rule_out(self) -> None:
        ivs = self._ivs()
        b: dict[str, RouteResult | str] = {
            ivs[0].interval_id: reading(ivs[0].interval_id, "350.00", None)
        }
        rules, missing = independent.build({"vic.bond.maximum": ivs}, {"vic.bond.maximum": b}, {})
        assert rules == {} and "2/3" in missing["vic.bond.maximum"]

    def test_write_records_the_pack_fingerprint(self, tmp_path: Path) -> None:
        path = independent.write(
            {},
            {"vic.bond.maximum": "no key"},
            route_b_model="m",
            pack_dir=PACK,
            path=tmp_path / "ip.yaml",
        )
        assert independent.recorded_fingerprint(path) == independent.pack_fingerprint(PACK)
        assert independent.read(path) == {}
        assert "vic.bond.maximum: no key" in path.read_text(encoding="utf-8")


# ---- verify --pack-only and the legal review block -------------------------------------------


class TestCommitted:
    def test_the_committed_pack_passes_its_pack_level_checks(self, tmp_path: Path) -> None:
        pack, gold = tmp_path / "pack", tmp_path / "golden"
        shutil.copytree(PACK, pack)
        shutil.copytree(GOLDEN, gold)
        checks = verify_committed(pack, gold, VERSIONS, evidence_root=ROOT)
        assert checks.failures() == []

    def test_a_hand_edited_pack_is_caught(self, tmp_path: Path) -> None:
        pack, gold = tmp_path / "pack", tmp_path / "golden"
        shutil.copytree(PACK, pack)
        shutil.copytree(GOLDEN, gold)
        target = pack / "vic.rent_increase.notice_period.v3.yaml"
        target.write_text(
            target.read_text(encoding="utf-8").replace('value: "90"', 'value: "80"'),
            encoding="utf-8",
        )
        failed = {
            r.check for r in verify_committed(pack, gold, VERSIONS, evidence_root=ROOT).failures()
        }
        assert "V12" in failed


class TestLegalReview:
    def test_only_rulegens_block_is_replaced(self, tmp_path: Path) -> None:
        path = tmp_path / "LEGAL_REVIEW.md"
        path.write_text(
            "# Legal review\n\nintro\n\n<!-- BEGIN GENERATED: python -m latch.legal "
            "worklist -->\nworklist\n<!-- END GENERATED -->\n",
            encoding="utf-8",
        )

        class P:
            versions: ClassVar[dict[str, Any]] = {}

        report.write_legal_review(P(), path)  # type: ignore[arg-type]  # only .versions is read
        report.write_legal_review(P(), path)  # type: ignore[arg-type]  # idempotent
        text = path.read_text(encoding="utf-8")
        assert text.count(report.BEGIN) == 1 and "worklist\n<!-- END GENERATED -->" in text
