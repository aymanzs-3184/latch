# Privacy — what Latch collects, where it lives, and for how long

Owner: privacy (bundle B). Implementation: `latch/privacy/`, `latch/db/audit.py`.
Spec: `docs/plans/privacy.md`. Last reviewed 2026-10-18 (D26).

Latch reads a student's residential lease. A lease names people (renter, rental provider,
agent, witness), and often carries phone numbers, email addresses and sometimes a date of
birth, passport or visa number. Latch needs none of that. It needs six values — rent amount,
rent period, bond amount, agreement date, start date, end date — and the clause text.

**The design rule:** personal information is removed *before* anything derived from the lease
is stored or sent to a model, and the six values are protected from that removal.

---

## 1. What is collected

| What | Why | Personal information? |
|---|---|---|
| The uploaded file (PDF or photo) | to read the lease | **yes** — the original, unredacted |
| Page text with personal details replaced by placeholders (`[PERSON_1]`, `[PHONE_1]` …) | extraction, clause review | no, once redacted (see §5 for the limits) |
| Page images with black boxes painted over the same details | the vision model and the "check this value" crop | no, once painted |
| The six extracted values, with confidences | the rule check | not identifiers on their own (see §4) |
| Clauses, labels, the rule determination, the report | the result the student sees | no |
| An anonymous case token (cookie) | to let the student come back to their result | a random token; only its sha256 is stored |
| Audit events | to explain any flag later | no — by construction (§4) |

Latch does not ask for a name, email or account, and does not collect location, contacts or
device identifiers.

## 2. Where it lives

| Data | Where | Region |
|---|---|---|
| Original upload | object store `raw/<case>/<doc>` | S3 `ap-southeast-2` (Sydney) |
| Painted page images | object store `derived/<doc>/page-<n>.png` | S3 `ap-southeast-2` (Sydney) |
| Redacted text, extraction, clauses, determination, report cache | Postgres (`core` tables) | managed Postgres, Sydney |
| Audit events | Postgres `audit_events` | managed Postgres, Sydney |
| Application servers (API + worker) | Fly.io | `syd` (Sydney) |

(Regions per `docs/plans/github.md` "Deploy" and `docs/plans/config.md`.)

## 3. How long it is kept

| Data | Lifetime | Enforced by |
|---|---|---|
| Original upload | **≤ 24 h**, and deleted as soon as processing finishes | bucket lifecycle rule (1 day) **and** the hourly purge tick (`raw_retention_hours`) |
| Painted images, redacted text, extraction, clauses, determination | **30 days** (`derived_retention_days`) | hourly purge tick: objects first, then rows |
| A case with no documents | 30 days after last seen | hourly purge tick |
| Audit events | 7 years (`audit_retention_days`) | append-only table (UPDATE/DELETE raise) |
| Everything about one document, on request | **immediately** | `DELETE` → `purge_document(reason="user_request")` |

Purge order is deliberate: **objects before rows**. A crash in the middle leaves a database row
pointing at an object that is already gone (harmless; retried), never an orphaned image with
no row to find it by (a leak). Each purge writes one audit event (`reason`, `objects_deleted`)
and nothing else; the audit trail of a purged document survives because `audit_events` has no
foreign key to `documents`.

## 4. Who processes it

| Processor | Receives | Notes |
|---|---|---|
| Object store (AWS S3, Sydney) | the original upload; painted images | |
| Postgres host (Sydney) | redacted text; extracted values; audit | |
| **Vision-language model provider** | **painted page images + redacted text** | see caveat 2 |
| Error reporting (Sentry) | stack traces **without** local variables, request bodies or cookies | `latch/privacy/scrub.py`, once wired in (§7) |

**Why the extracted values are in the audit log.** The architecture requires that any flag can
be explained later from its inputs and their confidences ("the bond was read as $3,500.00 with
confidence 0.91"). So the audit `extraction` event records each of the six values. With names,
contacts and identifiers redacted, a rent of $520 a week and a start date are not identifiers.
The audit schemas (`latch/db/audit.py`) are strict: every event type has an allow-list of keys,
unknown keys are rejected, and every free string is capped at 64 characters, so there is no
room for document text even by mistake.

## 5. How redaction works, and its limits

- **Label-anchored names.** A name is redacted where the lease *labels* it: "Renter's name",
  "Rental provider's name", "Agent's full name", "Witness:", "Account name:", and the pre-2021
  wording ("Tenant's name", "Landlord's name"). The party vocabulary comes from
  `latch.legal.eras`, so both eras are covered by the same code. The value may be on the same
  line or alone on the next line (the prescribed form puts label and value in separate cells).
- **Addresses** (`redact_addresses`, on by default since D26): the premises ("Address:",
  "Address of the rented premises", "Premises address", and OCR misreadings of the label), the
  address for service and the parties' addresses, wherever a label introduces them; a labelled
  address is also redacted where it repeats.
- **Free-text names** (`ner_enabled`, D26): Presidio + spaCy find names outside labels ("Alex
  may keep a cat"), filtered against lease words, streets, suburbs and firms; with it on, the
  first name of a labelled person is redacted on its own as well.
- **Patterns** for email, Australian phone numbers, and — only next to their trigger words —
  passport numbers, visa grant numbers and dates of birth.
- **The never-redact guard.** A token that reads as money, or as a date outside a
  date-of-birth context, is never redacted, so the six lease values always survive.
- **Placeholders** are stable within one document (the same person is `[PERSON_1]` throughout)
  and the original-to-placeholder map exists only in memory for the duration of one call.
- **Images** get solid black boxes over the same words, and are re-encoded so no metadata from
  the upload (camera EXIF, text chunks, ICC profile) survives.

**Limits, stated plainly:**

- A name **not** next to a label — e.g. "Alex may keep a cat" in an additional term — is
  redacted only with `privacy.ner_enabled`. On the corpus with such names injected, NER found
  92.6 % of them (precision 98.4 %): it is a statistical model and will miss some names. It is
  recommended on in production; the code default is off so tests start fast. If its model is
  missing, turning it on fails at startup rather than silently running without it.
- Address recall on the corpus: clean 100 %, scan 100 %, photo 92.6 % (a photo can split the
  address over two lines).
- Measured recall today is on Bundle B's **stand-in** corpus (48 synthetic text-layer leases,
  412 injected PII strings): 100 % on `clean` and `scan`, with all six fields intact. The same
  author wrote that corpus and the redactor, so this is a floor check, not an independent
  measurement. The test (`latch/privacy/tests/test_recall.py`) re-runs unchanged against
  bundle D's real corpus once `corpus/manifest.jsonl` exists, and that number is the one to
  quote.

## 6. Two honest caveats

1. **The original file exists in object storage before redaction runs.** The browser uploads
   straight to the bucket (presigned PUT), so the unredacted file is stored, briefly, before any
   Latch code has seen it. This is unavoidable with direct-to-storage upload. It lives only under
   `raw/`, is never copied, is deleted when processing finishes, and is expired by the bucket's
   1-day lifecycle rule even if the application fails to delete it. Redaction itself happens
   in memory: the unredacted *text* is never written anywhere.

2. **The model provider receives the (painted) page images and redacted text, and may process
   them outside Australia.** As configured by default (`latch/config/extraction.py`:
   `provider = "openai"`, `base_url = "https://api.openai.com/v1"`; the `llm` classifier uses
   the same endpoint; the `claude-cli` provider uses Anthropic), the provider processes in the
   United States. Even redacted, a lease page is about an identifiable tenancy, so this is a
   cross-border disclosure under **Australian Privacy Principle 8**.

   **Decision (D26): the claim is qualified.** Latch does not say that data stays in Australia;
   the upload page says "the model provider may process the redacted pages outside Australia"
   (`web/src/lib/flow-messages.ts`, checked by `web/tests/privacy-copy.test.mjs`). Addresses are
   redacted by default to reduce what crosses the border.

   To keep the statement true, `privacy.overseas_model_processing = "forbidden"` makes prod
   refuse to start unless every model host that would receive document data is listed in
   `privacy.in_region_model_hosts` (`latch/privacy/residency.py`). Moving to an Australian-region
   endpoint is configuration plus a provider agreement, which a person must sign; when that
   happens, record the provider and its terms here and switch the policy to `forbidden`.

## 7. Logs and error reports

- Logs are JSON and carry ids and hashes, never document text, extracted values or names
  (`CLAUDE.md`). `ScrubFilter` rejects any log record carrying an `extra` key named `text`,
  `body`, `words`, `value`, `values` or `content`.
- `sentry_before_send` drops request bodies, cookies and every stack frame's local variables,
  and any breadcrumb longer than 200 characters.
- `api` and `jobs` install both at startup through `latch/jobs/observability.py` `setup()`.
