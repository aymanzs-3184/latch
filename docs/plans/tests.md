# tests.md — `tests/architecture/` and `tests/integration/`

**Cross-cutting guarantees.** Unit tests live inside each package. This folder holds
only the tests that span packages: the architecture written down in a form CI can
check, and end-to-end runs through the real API, queue and database.

Suggested bundle: D. Phase 0 (skeleton + `test_e2e_stub.py`) → Phase 1.

## Boundaries

- **You own:** `tests/architecture/**`, `tests/integration/**`, `mk/tests.mk`.
  Root `conftest.py` is shared and frozen after Phase 0 (it only registers
  `pytest_plugins = ["latch.testing.db"]`).
- **You read:** everything's public surface (factories, `latch.rules.loader`,
  `latch.rules.messages`, `latch/legal/data/versions.json`, `latch/report/locales/*.yaml`,
  `latch.api.main.create_app`, `latch.jobs.runner.drain`, corpus manifest).
- **You never touch:** package code. A failing architecture test is a finding for the
  owning folder — open an issue/request, don't patch their code.

## Architecture tests

### `test_no_network_in_engine.py`
```python
def test_engine_makes_no_io(monkeypatch, golden_inputs):
    engine = Engine(load_pack(PACK_DIR, env="test"))        # loading reads files — do it BEFORE patching
    def boom(*a, **k): raise AssertionError("I/O from the rule engine")
    for target in ("socket.socket", "socket.create_connection", "socket.getaddrinfo"):
        monkeypatch.setattr(target, boom)
    monkeypatch.setattr("builtins.open", boom)               # no file I/O after load either
    monkeypatch.setattr("pathlib.Path.read_text", boom)
    monkeypatch.setattr("pathlib.Path.read_bytes", boom)
    for inp in golden_inputs:                                # every golden case, evaluation mode
        engine.determine(**inp, mode="evaluation")
```
`golden_inputs` is loaded from `latch/rules/tests/golden/*.yaml` (read-only).

### `test_determinism.py`
- Same inputs × 50 → one distinct JSON.
- Shuffle insertion order of `facts` and order of `labels` → same JSON.
- Subprocess runs with `PYTHONHASHSEED` ∈ {0, 1, 4242} → same sha256 of the JSON.

### `test_effective_dating.py`
For every rule id and every version in the loaded pack, generate anchors at
`effective_from - 1d`, `effective_from`, `effective_to - 1d`, `effective_to` and assert the
selected version (or `no_version_in_force`). Generated from the pack, so new versions are
covered automatically.

### `test_rule_dates_match_act_versions.py`
For each rule version: `effective_from == versions[boundary.act_id][boundary.version_no].effective_from`
from `latch/legal/data/versions.json` (boundary may be the Act or a regulation); if
`effective_to` is set, it equals the `effective_from` of some version of some listed
instrument; and `act_version` is the RTA version in force on `effective_from`. This catches a typo'd commencement date — the most dangerous kind of
legal bug because every test written against the typo passes.

### `test_message_keys.py`
`required_message_keys(pack)` × `{title, body, next_action}` ⊆ keys of every file in
`latch/report/locales/`. Keeps rules and report in step without either editing the other.

### `test_engine_output_is_language_free.py`
Every `message_key` matches `^[a-z0-9_.]+$`; every param value matches a canonical pattern
(money `^\d+\.\d{2}$`, ISO date, integer, enum value). The engine emits no prose.

### `test_enable_gate.py`
Scan the pack. Every `enabled: true` rule must:
- contain no `PENDING_LEGAL_REVIEW`;
- be `machine_verified` or `certified`;
- have an `evidence` file whose sha256 equals `evidence_sha256`, with every check marked
  passed in it;
- have a non-null `certified_by` if `rules.require_certified` is true.

`load_pack(..., env="prod")` must succeed on the committed pack.

### `test_sensor_not_judge.py`
- Contract: classifier `Flag` with `BREACH` raises.
- Database (`@pytest.mark.db`): inserting a `flags` row with `origin='classifier',
  outcome='breach'` violates `classifier_never_breach`.
- Pipeline: with a fake classifier labelling every clause `review` at p=1.0, the final
  `Determination` has zero `BREACH` flags from `origin="classifier"`.

### `test_gate_threshold.py`
With a fake extractor returning bond at confidence 0.84, the RULES stage is never reached
until an answer is posted (the value below threshold cannot reach the engine).

## Integration tests (`@pytest.mark.db`; need `make dev-up`)

Shared fixture: `app = create_app(settings, deps)`; `client = httpx.AsyncClient(
transport=ASGITransport(app), base_url="http://test")`; uploads go to real MinIO via
the presigned URL with a plain `httpx.put`; the worker runs via
`await latch.jobs.runner.drain(settings, deps)`.

- **`test_e2e_stub.py`** (Phase 0, must always pass): all stubs; upload
  `latch/contracts/fixtures/lease_sample.pdf` → check → drain → job `succeeded` → report
  validates as `Report`.
- **`test_e2e_gate.py`**: stub extractor returning `extraction_needs_input.json` →
  `needs_input` → `GET review` → `POST answers` → drain → `succeeded`; the extractor ran once.
- **`test_e2e_replay.py`** (`slow`): real text layer, redactor, replayed extraction, real
  segmenter, ONNX classifier, real engine, real composer on 3 CI-subset corpus cases.
  Assert the production pipeline and `latch.evaluation.runner.run_case` agree on:
  extraction, gated fields, timeline, clauses, labels, and every rule result's `inputs`.
  (Outcomes can differ only where production mode hides disabled rules.) This is what
  keeps the evaluation honest about the product.
- **`test_e2e_purge.py`**: `DELETE /v1/documents/{id}` → objects under `raw/` and
  `derived/` gone, rows gone, audit rows present.
- **`test_e2e_idor.py`**: a second cookie can't read the first case's job, review, report.
- **`test_migrations.py`**: empty DB → `alembic upgrade heads` → `alembic check` (no diff)
  → `alembic downgrade base` → `upgrade heads` again.

## Tasks

- **T0 (Phase 0)** root `conftest.py`, `tests/integration/test_e2e_stub.py`.
- **T1** Architecture tests that need only `rules` + `legal` data: no-network,
  determinism, effective dating, rule/act dates, enable gate, language-free.
- **T2** `test_message_keys.py`, `test_sensor_not_judge.py`, `test_gate_threshold.py`.
- **T3** Integration: gate, purge, IDOR, migrations.
- **T4** `test_e2e_replay.py` once cassettes and the ONNX bundle exist.

## Done when

All of the above run in CI (`github.md`), and each one has been seen to **fail** once
(break the thing on a scratch branch, watch it go red) — an architecture test that has
never failed hasn't been proven to test anything.
