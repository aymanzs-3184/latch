# Phase 5 plan — model re-reads (IMPLEMENTATION_PHASES P5.1–P5.3)

Written 2026-10-17. Plan → implement → verify, one task at a time; the workboard is updated
as each step lands.

## Workboard rule (from the project owner, 2026-10-17)

> Human verification is a later stage. Any structural change or issue in the core stack (rule
> engine, corpus, legal documents) is resolved by the AI in this session, with the reasoning
> written down. 🧑 markers are not a reason to stop.

P5 says "🧑 runs Colab". No Colab here, and no API keys. What this machine has: **Ollama 0.32
with network access**, 8 CPU cores, 16 GB RAM, a 2 GB GPU. The plan's open models
(`docs/notes/colab-model-server.md` §1) run on it directly — the guide's §8 "no Colab" route —
so the person-only step disappears; it is just slower (CPU).

| Job | Model (Ollama) | Company (V5) |
|---|---|---|
| rulegen route A re-read (2019 bond intervals only) | `qwen2.5:7b` | alibaba |
| rulegen route B re-read (4 bond intervals) | `gemma3:12b` | google |
| extraction cassettes (P5.2) | `qwen2.5vl:7b` | alibaba |
| classifier re-score (P5.3) | `qwen2.5:7b` | alibaba |

## Workboard

| Task | Status | Notes |
|---|---|---|
| P5.1a route B: normalised alignment + raw spans in cassettes | **done** | `extract_b._locate_normalised`; replay re-derives from spans |
| P5.1b per-interval params (`only_with`) + multi-model replay | **done** | + `rulegen extract --rule/--interval`; per-interval company check |
| P5.1c engine: `undetermined_when`, derived `fixed_term_over_5_years` | **done** | ladder step 5b; 10 engine/derive tests |
| P5.1d template + golden cases + targets.yaml resolution | **done** | reg 9 → `modelled`; `test_phase5.py` 16 tests |
| P5.1e readings (route A qwen, route B gemma) + rebuild + review enabled set | **done 2026-10-19** | route A claude-cli (D25); route B gemma3:12b on Colab via tunnel with `PARAM_NOTES_B`; v2 enabled, 16/16 (D27) |
| P5.2 `latch/evaluation/record.py` + clean-tier cassettes | todo | |
| P5.3 classifier re-score with qwen2.5:7b | **done** | 26/32, macro-F1 0.81, recall 82%, FFR 24% (`classifier-results.md`) |

## P5.1 — unlock `vic.bond.maximum` v1 and v2

### Legal analysis (decided here, recorded in `targets.yaml`)

- **v1 (2011-01-01 → 2019-04-03)**: s 31(3)(a) "$350", nothing prescribed under (3)(b) (D21).
  The value is not in doubt; route B's span "did not align exactly" and the cassette kept no raw
  spans, so the only fix is a fresh route B reading with a tolerant-but-exact alignment.
- **v2 (2019-04-03 → 2021-03-29)**: reg 9 RTR 2019 prescribes **$760** under s 31(3)(b) only for
  "a tenancy agreement for a fixed term of more than 5 years **in the standard form tenancy
  agreement prescribed for the purposes of section 26(1A)(b)(ii)**". s 26(1A)(b) lets a 5-year-plus
  lease use either form, so a lease of more than 5 years has threshold $760 (long form) or $350
  (ordinary form). The form is not one of the six fields Latch reads. Therefore:
  - not a 5-year-plus fixed term (incl. periodic): threshold $350 — unchanged;
  - 5-year-plus fixed term, weekly rent ≤ $350: the cap applies under either form → normal check;
  - 5-year-plus, rent > $760: the cap applies under neither form → `not_applicable`;
  - 5-year-plus, $350 < rent ≤ $760: **depends on the form** → `insufficient_data`
    (reason `undetermined`), never a breach and never a false "does not apply".
  D21's "narrower_case_conservative" answered `not_applicable` in that band, which is wrong for a
  long-form lease; the new treatment is `modelled` and strictly more honest.
- "More than 5 years": a fixed term from `start_date` to `end_date` (both inclusive) is more than
  5 years iff `end_date >= start_date + 5 years` (IOLA s 44: calendar years; 29 Feb → 28 Feb).
  No end date (periodic) → false. A missing start date with an end date → the fact is not derived.
  "False" is always the safe direction: it can only turn a breach into `not_applicable`, never the
  reverse.

### Changes

a. **Route B alignment** (`extract_b.reading_from_spans`): a span counts when
   `document[start:end] == text` (exact) **or** when the span text, normalised with
   `latch.legal.normalise.normalise`, occurs exactly once in a section block's normalised text
   (status `normalised`; the quote stored is the document's own characters). Cassettes now store
   the raw spans; replay re-derives the reading from them, so later alignment fixes apply offline.
b. **Per-interval params**: `targets.yaml` param key `only_with: [act_id/section_id]` — the param
   is asked for only in intervals whose sources include that provision. `long_lease_threshold`
   has `only_with: [rtr2019vic/9]`. Every other bond interval's request is byte-identical, so its
   GPT-5.5 / Gemini cassettes still replay and v3 (enabled, D19 sign-off) is untouched.
   **Multi-model replay**: `LATCH_RULEGEN_REPLAY_MODEL` and `LATCH_RULEGEN_ROUTE_B_MODEL` accept a
   comma-separated list; the first model with a cassette answers, and the evidence records the
   model that actually did. The company check runs per interval (route A's answering model vs
   route B's).
c. **Engine** (`latch/rules`): optional `undetermined_when` expression (after
   `not_applicable_when`, before compute) → `INSUFFICIENT_DATA` / `undetermined`.
   `derive.fixed_term_over_5_years` (bool) from `start_date` + `end_date`.
d. **Template**: when `long_lease_threshold` is a constant, `inputs.derived` gains
   `fixed_term_over_5_years`, `not_applicable_when` picks the threshold by it, and
   `undetermined_when` covers the band. Golden cases (V12) gain long-lease probes either side of
   both thresholds so V14 can kill a mutated `long_lease_threshold`.
e. **Readings**: route A (qwen2.5:7b, 3 samples, OpenAI-compatible client to Ollama) for the two
   2019 intervals; route B (gemma3:12b through LangExtract) for 2011-01-01, 2011-09-01, 2019-04-03,
   2019-07-01. Then `python -m rulegen all --mode session --route-b replay` offline, verify, and
   review the enabled set (v3 must stay as it is).

## P5.2 — extraction cassettes

`latch/evaluation/record.py` (`python -m latch.evaluation.record`): for each clean-tier case (the
CI subset first), the production path text layer → redact → paint → `VlmExtractor` in record
mode against Ollama (`qwen2.5vl:7b`), writing `latch/evaluation/fixtures/vlm/`. Resumable
(existing cassettes are reused), with a per-case summary (fields right / gated) so the recording
is also a first accuracy number.

## P5.3 — classifier re-score

`LATCH_CLASSIFIER__LLM_MODEL=qwen2.5:7b` against Ollama on the public test half; cassettes kept;
row added to `docs/phase-notes/classifier-results.md`.

## Done when

`python -m rulegen all --mode session --route-b replay` exits 0 offline with the new cassettes;
`verify --pack-only` passes; rules/rulegen/architecture tests pass; bond.maximum v1/v2 enabled
or the remaining blocker stated precisely; P5.2 cassettes committed with a replay test; P5.3 row
written.
