# Latch — implementation plans (index)

This folder turns `Latch_Architecture_And_Tech.md` into per-folder implementation
briefs that can be handed directly to a Claude Code or Codex thread.

- Put `CLAUDE.md` at the repo root (and `ln -s CLAUDE.md AGENTS.md` for Codex).
- Put every other file in `docs/plans/`.
- To start a thread: *"Read CLAUDE.md and docs/plans/rules.md. Do task R3."*
  Each plan has numbered tasks sized for one agent session.

Optional: drop a one-line `CLAUDE.md` into each package folder
(e.g. `latch/rules/CLAUDE.md` containing `@../../docs/plans/rules.md`) so Claude Code
loads the plan automatically whenever it works in that folder.

## Files

| File | Covers | Phase |
|---|---|---|
| `CLAUDE.md` | Central context every agent reads | 0 |
| `_foundation.md` | Phase 0 walking skeleton: root files, stubs, CI skeleton | 0 |
| `contracts.md` | `latch/contracts/` — every cross-boundary type, fully specified | 0 |
| `config.md` | `latch/config/` — settings, one file per package | 0 |
| `db.md` | `latch/db/` — base, session, partitioned models, branch-per-partition migrations | 0 → 1 |
| `rules.md` | `latch/rules/` — effective-dated rule engine | 1 |
| `extraction.md` | `latch/extraction/` — VLM, confidence, text layer, segmentation | 1 |
| `jobs.md` | `latch/jobs/` — worker, pipeline stage machine, composition root | 1 |
| `api.md` | `latch/api/` — FastAPI routes, case tokens, OpenAPI snapshot | 1 |
| `legal.md` | `latch/legal/` — temporal corpus of the Act | 1 |
| `privacy.md` | `latch/privacy/` + `latch/db/audit.py` — redaction, retention, audit | 1 |
| `rule_authoring.md` | `rulegen/` — legal source inventory + automated generation and verification of the rule YAML | 1 (urgent) |
| `retrieval.md` | `latch/retrieval/` — hybrid search | 2 |
| `classifier.md` | `latch/classifier/` — baseline + fine-tuned encoder | 1 |
| `report.md` | `latch/report/` — determination → localised report | 1 |
| `web.md` | `web/` — Next.js client | 1 |
| `corpus.md` | `corpus/` — synthetic lease generator | 1 |
| `evaluation.md` | `latch/evaluation/` — harness, metrics, gate | 1 |
| `tests.md` | `tests/architecture/`, `tests/integration/` | 1 |
| `github.md` | `.github/` — CI workflows, CODEOWNERS | 0 → 1 |

## Suggested workstream bundles (people not assigned)

These bundles keep each person's folders disjoint. They mirror the split in the
architecture doc but are labelled A–D so the team can decide who takes which.

| Bundle | Folders | Weight |
|---|---|---|
| **A — Determination & pipeline** | `rules`, `extraction`, `jobs`, `api`, `db` (base, session, repo, `models/core.py`, `models/determination.py`) | Heaviest |
| **B — Legal data & trust** | `legal`, `rulegen` (+ generated `latch/rules/pack/`), `privacy` (+ `db/audit.py`), `retrieval` (phase 2), `db/models/legal.py`, `docs/DATA.md`, `docs/LEGAL_REVIEW.md` | Medium-heavy |
| **C — Product surface & classifier** | `classifier`, `report`, `web`, `db/models/clauses.py` | Medium-heavy |
| **D — Validation** | `corpus`, `evaluation`, `tests`, `.github`, `db/models/evaluation.py` | Medium |

If A proves too heavy, move `api` to C: the web client is `api`'s only consumer,
and the HTTP contract is frozen in `latch/contracts/http.py`, so the move costs nothing.

## Order of work

```
Phase 0  (1–2 days, ONE driver, all four review)          ← blocks everyone
  _foundation.md + contracts.md + config.md + db.md §Phase 0
  Exit: `make e2e-stub` green on main — a fixture lease flows upload → report
        through stubs in every stage.

Phase 1  (parallel, ~3 weeks)                              ← no cross-blocking
  Each bundle replaces its stubs with real implementations.
  Everyone codes against contracts + fixtures, never against each other's code.

  Integration checkpoints (15 min, whole team):
   C1 end of week 1: each folder's real impl behind its factory, stub still selectable
   C2 end of week 2: `make eval` runs on real corpus with replayed VLM fixtures
   C3 end of week 3: eval gate enforced on PRs; deploy to Fly/Vercel

Phase 2  retrieval + verification (after the MVP ships)
```

Dependency graph (arrows = "imports contracts produced by"; nobody blocks on code):

```
web ──HTTP──▶ api ──▶ jobs ──▶ {privacy, extraction, classifier, rules, report}
                                  report ──▶ legal (citations)
evaluation ──▶ jobs.pipeline (in-process) + corpus manifest
tests/architecture ──▶ rules, legal, contracts
```

## Why merge conflicts stay near zero

1. **Disjoint folders** per bundle, enforced by CODEOWNERS.
2. **Contracts + fixtures frozen in Phase 0**, so nobody waits on or edits
   anybody else's code to integrate.
3. **Stubs behind fixed factory names** — the composition root
   (`latch/jobs/wiring.py`) is written once in Phase 0 and never needs editing.
4. **Every "shared" file is pre-split** into per-folder fragments:
   - `Makefile` → `include mk/*.mk` (one `.mk` per folder)
   - `latch/config/` → one settings file per package, root composes all of them in Phase 0
   - `pyproject.toml` → all dependency groups pre-declared in Phase 0
   - Alembic → one branch + versions folder per partition (no "two heads" problem)
   - `docs/PHASE_NOTES.md` → `docs/phase-notes/<folder>.md`
   - cross-folder asks → `docs/requests/<one-file-per-request>.md`
5. **`uv.lock`** is the only file that can still conflict; resolve by regenerating.

## Decisions to ratify in the Phase 0 meeting

These refine or change the architecture doc. Each becomes a `D<n>` entry in
`docs/DECISIONS.md` once agreed.

1. **Migrations: branch-per-partition (Option C)** instead of A or B. Alembic
   supports multiple labelled branches natively; `alembic upgrade heads` applies all.
   Two people generating migrations the same day no longer collide. (`db.md`)
2. **Config is split per package, not per person**, because people are not yet
   assigned. (`config.md`)
3. **Three contract files added:** `contracts/http.py` (API DTOs, so `web` and `api`
   can proceed independently), `contracts/report.py` (the `Report` object) and
   `contracts/audit.py` (`AuditEvent`). `Timeline` gains an optional
   `increase_effective_date` (an event date, not an anchor) so rent-increase rules
   have both ends of the notice period.
4. **The six extracted fields** proposed as `rent_amount`, `rent_period`,
   `bond_amount`, `agreement_date`, `start_date`, `end_date`. The model reads
   what is printed; converting to weekly rent is rule-engine code.
5. **Rules are machine-generated and machine-verified** (`rule_authoring.md`). The four
   MVP rules are bond maximum, rent-increase notice, rent-increase frequency and bond
   lodgement. A rule is enabled only when every automated check passes
   (`machine_verified`). The report labels such rules "not reviewed by a lawyer", and
   `rules.require_certified` can later demand a human sign-off.
6. **Bounding boxes come from the text layer, not the model.** The verbatim
   cross-check that finds the value also locates it. VLMs are poor at coordinates.
7. **`effective_to` is exclusive** everywhere (rules, act versions, section intervals).
8. **Engine has an evaluation mode** that evaluates disabled (uncertified) rules
   so the harness can measure them; production mode never surfaces them.
9. **Cross-site cookies:** the web app proxies `/api/*` to Fly via Next.js rewrites
   so the case cookie is first-party (Safari blocks third-party cookies).
10. **"BM25" wording:** Postgres `ts_rank_cd` is not BM25. Either say "Postgres
    full-text ranking" or compute BM25 in Python (`retrieval.md`).
11. **Raw uploads:** the original file necessarily exists in object storage before
    redaction runs. It lives under a `raw/` prefix with a 24 h lifecycle rule; only
    redacted text is persisted in Postgres. The deck should say this, not "before
    anything is persisted". (`privacy.md`)
