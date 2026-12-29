# privacy.md — `latch/privacy/` + `latch/db/audit.py`

**The trust boundary.** Redacts personal information before anything derived is
persisted or sent to a model, paints the same redactions onto page images, enforces
retention, purges on request, and is the only writer of the audit log.

Suggested bundle: B. Phase 1.

## Boundaries

- **You own:** `latch/privacy/**`, `latch/db/audit.py`, `latch/config/privacy.py`,
  `mk/privacy.mk`, `docs/PRIVACY.md` (new).
- **You read:** `latch.contracts`, `latch.config`, `latch.db.repo`, `latch.db.session`,
  `latch.db.models.core` (the `audit_events` table), `latch.legal.eras`.
- **Ports you implement:** `Redactor` (`build_redactor`), `AuditSink` (`build_audit_sink`),
  plus functions `purge.purge_due`, `purge.purge_document` (signatures fixed in Phase 0).
- **Consumers:** `jobs` (redact, paint, audit, purge tick), `api` (purge on DELETE, audit).

## Files

```
latch/privacy/
  __init__.py        build_redactor(s), build_audit_sink(s, sm)
  _stub.py
  patterns.py        compiled regexes + label lexicon (era-aware)
  redact.py          RuleBasedRedactor: detect spans on the word stream
  paint.py           draw redaction boxes onto page PNGs
  placeholders.py    stable per-document numbering ([PERSON_1], [PERSON_2] …)
  retention.py       deadlines from settings
  purge.py           purge_document, purge_due
  scrub.py           sentry before_send + logging filter (drop locals/request bodies)
  tests/
latch/db/audit.py    SqlAuditSink + per-event payload schemas
```

## What gets redacted

| Kind | Detector | Notes |
|---|---|---|
| `PERSON` | **Label-anchored**: words following Form 1 labels ("Renter's name", "Rental provider's name", agent name, witness, signature blocks) up to the next label or line end. Labels in both eras via `eras.expand_terms` ("Tenant's name", "Landlord's name"). | Highest precision; covers the prescribed form. |
| `PERSON` (free text) | Optional NER (Presidio + spaCy `en_core_web_sm`) behind `privacy.ner_enabled` | Off by default; turn on only if the corpus shows names in additional terms slipping through. |
| `EMAIL` | RFC-ish regex | |
| `PHONE` | AU mobile/landline: `(?:\+?61\s?|0)[2-478](?:[\s-]?\d){8}` | |
| `PASSPORT` | `\b[A-Z]{1,2}\d{7}\b` within 6 tokens of "passport" | context-gated to avoid false positives |
| `VISA` | `\b\d{13}\b` within 6 tokens of "visa"/"grant" | |
| `DOB` | a date within 6 tokens after "date of birth" / "DOB" / "born" | **only** in that context |
| `ADDRESS` | label-anchored ("address for service", renter's address) | only if `redact_addresses` (decision pending — the premises address is not one of the six fields) |

**Never-redact guard:** a token that `latch.extraction`-style parsing would read as money,
or a date outside a DOB context, is never redacted. The six fields must survive
redaction untouched, or the verbatim cross-check breaks. Test this with the corpus.

## `redact.py`

```python
class RuleBasedRedactor:  # implements Redactor
    IS_STUB: ClassVar[bool] = False

    def redact(self, pages: Sequence[PageText]) -> RedactionResult:
        numbering = (
            Placeholders()
        )  # in-memory only; the original→placeholder map is never persisted
        out_pages, spans = [], []
        for p in pages:
            hits = _detect(
                p.words
            )  # list[(kind, start_word, end_word_exclusive)], non-overlapping, sorted
            words = list(p.words)
            for kind, a, b in reversed(hits):
                ph = numbering.get(kind, _norm(" ".join(w.text for w in words[a:b])))
                box = _union(words[a:b])
                spans.append(
                    RedactionSpan(
                        kind=kind,
                        placeholder=ph,
                        page=p.page,
                        boxes=tuple(_to_bbox(w, p.page) for w in words[a:b]),
                    )
                )
                words[a:b] = [Word(text=ph, x0=box.x0, y0=box.y0, x1=box.x1, y1=box.y1)]
            out_pages.append(p.model_copy(update={"words": tuple(words), "text": _rejoin(words)}))
        return RedactionResult(pages=tuple(out_pages), spans=tuple(sorted(spans, key=_span_key)))
```

- `_rejoin` must use the **same joining rule** as `extraction/text_layer.py`
  (words by `" "`, lines by `"\n"`) — agree it via the fixture `pages.json`, and test it.
- Overlapping detections: keep the longest; ties by kind priority
  `PERSON > DOB > PASSPORT > VISA > EMAIL > PHONE > ADDRESS`.
- Same person spelled identically → same placeholder (`_norm` = casefold + collapse spaces).

## `paint.py`

```python
def paint(
    images_png: Sequence[bytes], result: RedactionResult, *, pad_px: int = 2
) -> tuple[bytes, ...]:
    """Solid black rectangles over every span box on its page. Deterministic PNG output
    (no metadata, fixed compression) so extraction cassettes still hit."""
```

`RuleBasedRedactor.paint` delegates here. The pipeline sends only painted images to
the VLM and stores only painted images under `derived/`.

## Retention and purge

| Data | Where | Lifetime |
|---|---|---|
| Original upload | object store `raw/<case>/<doc>` | bucket lifecycle 1 day **and** app purge after processing |
| Painted page PNGs | `derived/<doc>/page-<n>.png` | `derived_retention_days` (30) |
| Redacted text, extraction, clauses, determination, report cache | Postgres (cascade from `documents`) | 30 days |
| Audit events | Postgres `audit_events` | 7 years, no PII by construction |

```python
async def purge_document(
    sm,
    store: ObjectStore,
    document_id: UUID,
    *,
    reason: Literal["retention", "user_request"] = "user_request",
) -> None:
    doc = await repo.get_document(sm, document_id)  # None → return (idempotent)
    n = await store.delete_prefix(f"raw/{doc.case_id}/{document_id}")
    n += await store.delete_prefix(f"derived/{document_id}/")
    await repo.delete_document_rows(sm, document_id)  # cascades
    await SqlAuditSink(sm).record(
        AuditEvent(
            event_type="purge",
            document_id=document_id,
            payload={"reason": reason, "objects_deleted": n},
        )
    )


async def purge_due(s: Settings, sm, store: ObjectStore) -> int:
    """Purge up to 100 documents whose purge_derived_after < now(); delete cases with no
    documents older than 30 days. Also delete raw/ objects of documents already PROCESSED."""
```

Order matters: delete objects **before** rows, so a crash leaves a row pointing at
nothing (harmless, retried) rather than an orphaned object with no row (a leak).

## Audit (`latch/db/audit.py`)

Payload schemas are strict — the privacy guarantee is that nothing can be written
that isn't on the list.

```python
Short = Annotated[str, StringConstraints(max_length=64)]  # no room for document text


class FieldAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Short | None
    confidence: float
    agreement: float | None
    found_in_text: bool | None
    source: Literal["model", "user"]


class ExtractionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: Short
    prompt_version: Short
    fields: dict[FieldName, FieldAudit]


class DeterminationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_pack_sha: Short
    engine_version: Short
    classifier_model_id: Short | None
    results: list[RuleResultAudit]  # rule_id, version, enabled, anchor, anchor_date,
    # outcome, reason_code, inputs, computed (dict[Short, Short])
    flag_ids: list[Short]


SCHEMAS: Final = {
    "extraction": ExtractionPayload,
    "gate_answer": GateAnswerPayload,
    "determination": DeterminationPayload,
    "report": ReportPayload,
    "purge": PurgePayload,
}


class SqlAuditSink:
    IS_STUB: ClassVar[bool] = False

    async def record(self, event: AuditEvent) -> None:
        payload = SCHEMAS[event.event_type].model_validate(event.payload).model_dump(mode="json")
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        async with transaction(self._sm) as s:
            s.add(AuditEventRow(..., payload=payload, payload_sha256=sha256(blob)))
```

Extracted values (rent, bond, dates) **are** recorded — the architecture requires "input
values and confidences" so a flag can be explained later. They are not identifiers once
names are redacted. Record this reasoning in `docs/PRIVACY.md`.

## `scrub.py`

- `sentry_before_send(event, hint)`: drop `request.data`, `request.cookies`, all frame
  `vars`, and any breadcrumb message longer than 200 chars.
- `ScrubFilter(logging.Filter)`: rejects records carrying `extra` keys named
  `text|body|words|value|values|content`.
`api` and `jobs` install both at startup (they read your module; you don't edit theirs).

## `docs/PRIVACY.md` — write it, the deck will need it

Cover: what is collected, where it lives (region), for how long, who processes it.
**Two honest caveats the architecture doc glosses over:**
1. The original file exists in object storage before redaction runs (unavoidable with
   direct-to-storage upload). It is short-lived (`raw/`, ≤ 1 day) and never copied.
2. The VLM provider receives the (painted) page images. If the provider processes
   outside Australia, that is an overseas disclosure under APP 8, and "Australian
   personal information stays in Australia" is not literally true. Either choose a
   provider/endpoint that processes in-region and document it, or qualify the claim.

## Tests

- Detector unit tests per kind, both eras' labels, never-redact guard (money, agreement date).
- Placeholder stability: same name twice → same placeholder; different names → different.
- `_rejoin` agrees with `latch/contracts/fixtures/pages.json`.
- Paint: pixels inside every span box are black; determinism (same input → same sha).
- **Corpus recall test** (`@pytest.mark.slow`): for leases in `corpus/manifest.jsonl` that
  record injected PII values, run text layer (fixture pages) → redact; assert none of the
  injected strings survive in any page text. Report redaction recall per tier.
- Audit: unknown key rejected; a 65-char string rejected; payload sha stable; UPDATE on
  `audit_events` raises (DB trigger).
- Purge: objects deleted before rows; idempotent; audit row survives the purge.

## Tasks

- **P1** `patterns.py`, `placeholders.py`, `redact.py` + unit tests.
- **P2** `paint.py` + tests; `build_redactor`.
- **P3** `latch/db/audit.py` schemas + `SqlAuditSink` + tests; `build_audit_sink`.
- **P4** `retention.py`, `purge.py` + tests.
- **P5** `scrub.py`; `docs/PRIVACY.md`.
- **P6** Corpus recall test (after corpus exists — use `corpus/manifest.jsonl`, read-only).

## Done when

`make test-privacy` green; `jobs/tests/test_no_unredacted_persisted.py` green with your
real redactor wired in; the corpus recall test reports ≥ 99% on `clean`/`scan`.
