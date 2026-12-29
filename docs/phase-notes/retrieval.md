# retrieval — handover notes (bundle B, Phase 5)

Hybrid, date-filtered search over the Act: `docs/plans/retrieval.md` RT1–RT4. RT5 (`verify.py`,
the NLI layer that must exist before retrieval is used in a report) is not built. **Retrieval is
off by default** (`retrieval.enabled = false`) and is not wired into `Deps`; the wiring is
integration patch I-017.

## What is where

| file | does |
|---|---|
| `chunk.py` | section interval → chunks: one per section up to ~350 tokens, else split at subsection labels `(1)`, `(4A)` at line start, packed greedily; every chunk headed `s 44 Rent increases`; chunks inherit the interval's `valid_from`/`valid_to` |
| `index.py` | builds/refreshes `legal_chunks` from `section_intervals` ⋈ `act_sections` (on `first_ver`, as the citation resolver joins). **Incremental**: keyed `(act_id, section_id, valid_from, chunk_ix)`, kept when `content_sha` + `valid_to` match; identical text embedded once |
| `embed.py` | `Embedder` protocol; `SentenceTransformerEmbedder` (MiniLM-L6-v2, 384-d, L2-normalised, `device: auto` = GPU if torch has one, halves the batch on CUDA OOM); `LazyEmbedder` for the factory |
| `lexical.py` | `bm25` = true BM25 (`rank_bm25`) over the date-filtered chunks; `fts` = Postgres `ts_rank_cd`, **not BM25**, reported as "Postgres full-text ranking". Section-number shortcut ("s 44") ranks that section first |
| `dense.py` | pgvector cosine, **exact** over the date-filtered chunks (see "Things that will bite you" 1) |
| `fuse.py` | reciprocal rank fusion, k = 60, deterministic tie-break |
| `expand.py` | adds the other era's party words via `latch.legal.eras.expand_terms` |
| `search.py` | `HybridRetriever`: rankings over chunks → collapsed to sections → RRF → whole `SectionText` as `SqlCitationResolver` builds it, plus each ranker's rank |
| `eval/queries.yaml`, `eval/run_eval.py` | 65 hand-written queries; recall@1/5/8, MRR, wrong-era rate, six configurations, sliced by era and vocabulary |
| `latch/db/models/legal.py` `LegalChunk` + `legal_0003` | the table, as in retrieval.md "Table", plus `content_sha` and a unique identity index |

## The temporal filter

`(CAST(:on AS date) IS NULL OR (valid_from <= :on AND (valid_to IS NULL OR :on < valid_to)))`,
in the `WHERE` of every ranker's query, **before** ranking. One fixed SQL string per query (no
SQL is built at runtime); a test checks the three copies are identical. `:on = NULL` turns it
off, and only the eval's "hybrid − temporal" ablation does that.

## Evaluation

`eval/queries.yaml`: 65 queries written by Claude Opus 5.5 (not the embedding model), across
bond, rent increases, fees, repairs, entry, pets/applications and ending a lease; 20 pre-2021,
45 post-2021; 23 use the pre-2021 words (landlord / tenant / tenancy), 4 of those for
post-2021 law (the hard case: old words for new law). That last slice is small; adding to it
is the cheapest way to make the expansion ablation more telling. Each relevant section was checked to exist on its query's date: that check
found three wrongly dated queries in the first draft (s 51A and s 68AA commenced only on
2025-11-25), now fixed. `run_eval.py --check` repeats it against the database.

**Results, 2026-10-05** (`make retrieval-eval`; `eval/results.json` has every slice). Index:
the Act only (rta1997vic), 2,771 chunks over 2,281 section intervals, 2,618 distinct texts
embedded on the MX230 GPU in ~75 s; the `--check` step passed (every query's section exists on
its date). All 65 queries, k = 8:

| config | recall@1 | recall@5 | recall@8 | MRR | wrong-era@8 |
|---|---|---|---|---|---|
| lexical (BM25) | 0.277 | 0.631 | 0.708 | 0.425 | 0.000 |
| lexical (Postgres FTS — not BM25) | 0.123 | 0.508 | 0.631 | 0.285 | 0.000 |
| **dense** | **0.492** | **0.800** | **0.877** | **0.627** | 0.000 |
| hybrid (BM25 + dense, RRF; the default) | 0.477 | 0.723 | 0.769 | 0.582 | 0.000 |
| hybrid − expansion | 0.508 | 0.723 | 0.769 | 0.597 | 0.000 |
| hybrid − temporal filter | 0.415 | 0.662 | 0.723 | 0.520 | **0.585** |

By slice (recall@8, hybrid / dense): pre-2021 0.850 / 0.950 (20 queries); post-2021
0.733 / 0.844 (45); legacy words 0.739 / 0.870 (23); current words 0.786 / 0.881 (42).

What the numbers say:

1. **The temporal filter is essential.** Without it, 58.5 % of returned sections are from the
   wrong date (a 2024 question answered with the 2011 or 2026 text), and recall drops too.
2. **Dense beats hybrid on this set; BM25 pulls hybrid down.** retrieval.md says to report
   whichever wins: here it is dense (recall@8 0.877 vs 0.769). The default stays hybrid until
   finding 4 is fixed and the comparison is re-run, because the gap is mostly that one cause.
3. **True BM25 beats Postgres full-text ranking clearly** (recall@8 0.708 vs 0.631, MRR 0.425
   vs 0.285), so `lexical_mode = bm25` is right.
4. **The parallel regimes crowd out the renter's own sections.** 30–35 % of the top-8 slots
   are rooming-house / caravan-park / site-agreement / SDA provisions (e.g. "how much notice
   before my rent goes up" ranks s 101 rooming houses, s 206V site agreements and s 152
   caravan parks above s 44). Simulated by dropping those Parts (Part taken from rulegen's
   parse): hybrid recall@1 0.477 → **0.600**, recall@8 0.769 → **0.846**; dense recall@8
   0.877 → **0.923**. Fixing it needs the Part stored with each section (see "Next").
5. **Expansion does not help here** (hybrid − expansion ≥ hybrid). Only 4 queries use old words
   for new law, the dense model already relates "landlord" and "rental provider", and adding
   terms to BM25 dilutes it. Keep it, but it is not pulling its weight on this set.

## Next

- **Store each section's Part** (`act_sections.part`, from `extract_sections`' `SectionRecord.part`,
  which is parsed but not stored today) and copy it onto `legal_chunks`; then exclude the
  parallel-regime Parts in search, using the same list as `rulegen/targets.yaml`
  (`parallel_regimes`). Measured upside in finding 4. Needs a `legal` migration and a re-ingest.
- More "old words for new law" queries (4 today), so the expansion ablation means something.
- RT5 (`verify.py`) before retrieval is used in any report.

## Things that will bite you

1. **Do not let pgvector's HNSW index answer a date-filtered query.** HNSW filters *after* its
   approximate search (ef_search = 40 by default), and most of the Act's chunks are from other
   dates, so `LIMIT 50` silently returns far fewer, depending on index build order. `dense.py`
   materialises the date-filtered set first and ranks it exactly (a few thousand rows:
   milliseconds; deterministic for the eval).
2. **`legal_chunks` is derived.** Rebuild after every `latch.legal derive`; `index` is
   incremental, so this costs only the changed sections.
3. **A YAML key called `on` is the boolean `true`** (YAML 1.1). The eval uses `date:`.
4. **"tenancy" alone is not in `latch.legal.eras`**, so expansion does not bridge "fixed term
   tenancy"; `end-05` measures that gap.
5. **CPU and GPU give the same vectors** (largest difference 2.3e-07 on the MX230), so an index
   built on one machine is searched correctly from the other.

## Commands

    make retrieval-index                     # build/refresh legal_chunks (needs Postgres)
    make retrieval-search Q="…" ON=2024-03-01
    make retrieval-eval                      # --check, then all ablations -> eval/results.json
    B-workaround/run.sh test retrieval       # unit tests; DB tests need Postgres on 5433
