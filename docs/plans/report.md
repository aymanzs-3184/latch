# report.md — `latch/report/`

**Determination → words.** Turns the engine's `message_key`s and params, the clause
labels, and resolved citations into a `Report` in English or Simplified Chinese. No
decisions are made here: the verdict is a pure function of outcomes already computed.

Suggested bundle: C. Phase 1.

## Boundaries

- **You own:** `latch/report/**`, `latch/config/report.py`, `mk/report.mk`.
- **You read:** `latch.contracts` (incl. `CitationResolver` port), `latch.config`,
  `latch.legal.eras` (`term`, `era_for`), `babel`.
- **You never touch:** `latch/rules/` — if you need a new message key or param, write a
  request file; the rules folder adds the param, you add the template.
- **Port you implement:** `ReportComposer` (`build_composer(s, citations)`).
- **Consumers:** `jobs` (pre-compose at REPORT stage), `api` (compose on demand + cache).

## Files

```
latch/report/
  __init__.py        build_composer(s, citations)
  _stub.py
  compose.py         Composer.compose(ctx, locale) -> Report
  verdict.py         verdict(determination) -> Verdict   (pure)
  fmt.py             template mini-language: {name:money|date|int|text}
  locales/
    en.yaml
    zh-Hans.yaml
  banned.py          phrases the product must never say, per locale
  tests/
```

## Verdict (`verdict.py`)

```python
def verdict(d: Determination) -> Verdict:
    enabled = [r for r in d.results if r.enabled]
    if any(f.outcome is Outcome.BREACH for f in d.flags):
        return Verdict.ISSUES_FOUND
    if any(f.outcome is Outcome.REVIEW for f in d.flags):
        return Verdict.WORTH_ASKING
    if enabled and all(r.outcome in (Outcome.INSUFFICIENT_DATA, Outcome.NOT_ASSESSED) for r in enabled):
        return Verdict.COULD_NOT_ASSESS
    return Verdict.NO_ISSUES_IN_SCOPE
```

Never "your lease is legal". `NO_ISSUES_IN_SCOPE` always comes with a non-empty
`not_checked` list saying what we don't look at.

## Locale files — flat keys, typed placeholders

```yaml
# locales/en.yaml
_meta: { locale: en, babel: en_AU }
verdict.issues_found.headline: "We found something worth acting on"
verdict.issues_found.summary: "{count:int} item(s) below look different from what the law allows."
verdict.worth_asking.headline: "A few things are worth asking about"
…
rule.vic.bond.maximum.breach.title: "The bond looks higher than the limit"
rule.vic.bond.maximum.breach.body: >
  Your bond is {bond_amount:money}. For a weekly rent of {weekly_rent:money}, the usual
  maximum is {cap:money} (one month's rent).
rule.vic.bond.maximum.breach.next_action: >
  Ask the {rental_provider:text} or agent how the bond was worked out before you pay it.
rule.vic.bond.maximum.compliant.title: "Bond is within the limit"
…
clause.fees.review.title: "A fee worth asking about"
clause.fees.review.body: "This clause mentions a charge other than rent or bond."
clause.fees.review.next_action: "Ask what the fee is for and whether it's required."
citation.label: "s {section_id:text}, Residential Tenancies Act 1997 (Vic), as in force on {on:date}"
citation.pending: "Legal reference pending review"
citation.machine_verified: "Automatically checked against the legislation; not reviewed by a lawyer."
citation.unavailable: "Section text not available for that date"
scope.not_checked.general: "Whether the rest of the agreement is lawful — we check a small number of specific things."
disclaimer: "General information, not legal advice. …"
referral.cav.name: "Consumer Affairs Victoria"
referral.rdrv.name: "Rental Dispute Resolution Victoria"
referral.tenants_vic.name: "Tenants Victoria"
```

Why flat: rule ids contain dots, so nested YAML would be ambiguous. Keys are exactly
`<message_key>.<part>` where parts ∈ `{title, body, next_action}`.

Vocabulary: the composer injects `renter`, `rental_provider`, `agreement` params using
`eras.term(key, era_for(timeline.agreement_date))`, so a 2019 lease reads "landlord".

## Template formatting (`fmt.py`)

```python
PLACEHOLDER = re.compile(r"\{(\w+)(?::(money|date|int|text))?\}")

def render(template: str, params: Mapping[str, str], *, babel_locale: str) -> str:
    def sub(m: re.Match[str]) -> str:
        name, kind = m.group(1), m.group(2) or "text"
        raw = params[name]                                # KeyError → test failure, not silent
        match kind:
            case "money": return format_currency(Decimal(raw), "AUD", locale=babel_locale)
            case "date":  return format_date(date.fromisoformat(raw), format="long", locale=babel_locale)
            case "int":   return format_decimal(int(Decimal(raw)), locale=babel_locale)
            case _:       return raw
    return PLACEHOLDER.sub(sub, template)
```

Params arrive as canonical strings (`"2686.67"`, `"2024-03-01"`) — the type lives in the
template, so the engine never needs to know about presentation.

## Composer (`compose.py`)

```python
class Composer:
    IS_STUB: ClassVar[bool] = False
    def __init__(self, locales: Mapping[str, Mapping[str, str]], citations: CitationResolver,
                 s: ReportSettings) -> None: ...

    async def compose(self, ctx: ReportContext, locale: Locale) -> Report:
        d, L = ctx.determination, self._locales[locale]
        era_params = self._vocab(d.timeline.agreement_date, locale)
        results = {r.rule_id: r for r in d.results}
        clauses = {c.clause_id: c for c in ctx.clauses}
        items = []
        for f in d.flags:                                    # order already deterministic
            params = {**era_params, **f.params,
                      **(results[f.rule_id].params if f.rule_id else {})}
            cite_label, excerpt = await self._citation(f, results.get(f.rule_id), L)
            items.append(ReportItem(
                flag_id=f.flag_id, outcome=f.outcome, severity=f.severity,
                title=self._t(L, f.message_key, "title", params),
                body=self._t(L, f.message_key, "body", params),
                next_action=self._t(L, f.message_key, "next_action", params),
                quoted_clause=_quote(clauses.get(f.clause_id)) if f.clause_id else None,
                citation_label=cite_label, citation_excerpt=excerpt))
        v = verdict(d)
        return Report(document_id=d.document_id, locale=locale, verdict=v,
                      headline=…, summary=…, items=tuple(_sort(items)),
                      checked=self._checked(d, L), not_checked=self._not_checked(d, L),
                      referrals=self._referrals(items, L), disclaimer=L["disclaimer"],
                      rule_pack_sha=d.rule_pack_sha, engine_version=d.engine_version)
```

- Item order: BREACH before REVIEW; then severity high→low; then `flag_id`.
- `_citation`: if `citation.pending_review` → `citation.pending`, no excerpt. If
  `citation.verification == "machine_verified"`, append `citation.machine_verified`
  ("Automatically checked against the legislation; not reviewed by a lawyer"). Else
  `await citations.resolve(citation, on=result.anchor_date)`; `None` →
  `citation.unavailable`. Excerpt: first ≤ `citation_excerpt_chars` of body, cut at a
  sentence boundary, ending "…".
- `_quote(clause)`: redacted clause text, ≤ 300 chars, cut at a word boundary.
- `_checked`: one line per enabled rule with a non-`NOT_ASSESSED` outcome (key
  `rule.<id>.scope`). `_not_checked`: disabled/insufficient rules (with reason) +
  `scope.not_checked.general`. Never empty.
- `_referrals`: map by category/rule — bond → RTBA + CAV; disputes → RDRV; always
  Tenants Victoria. URLs come from `ReportSettings.referral_urls` (your settings file).
- Pure apart from the resolver call: same context → identical `Report` JSON.

## Chinese (zh-Hans)

The architecture step "translated last, from finished text" is implemented as
**translated templates**, not machine translation at runtime:
- Deterministic, testable, no model in the report path, and it removes ~6 s of latency.
- Numbers, dates and citations are inserted by `fmt.render` with the zh Babel locale
  *after* template selection — a translation can never alter a legal number.
- Every zh string is reviewed by a fluent speaker; record reviewer + date in
  `locales/zh-Hans.yaml` `_meta`.
If the team later wants LLM translation for free text, it must translate English with
placeholders masked and re-insert values afterwards; keep it out of the MVP.

## Banned phrases (`banned.py`)

```python
BANNED = {
  "en": [r"\billegal\b", r"\bunlawful\b", r"\byour lease is (legal|valid|fine)\b",
         r"\bguarantee", r"\bdefinitely\b", r"\blegal advice\b(?! *\.)"],
  "zh-Hans": ["违法", "非法", "保证", "法律建议(?!。)"],
}
```

A test renders every template with sample params and asserts none match (the disclaimer
"not legal advice" is whitelisted by exact key).

## Tests

- `test_locale_parity.py`: same key set in `en` and `zh-Hans`; same placeholder names
  and kinds per key.
- (`tests/architecture/test_message_keys.py`, validation folder, checks every
  `required_message_keys(pack)` exists here.)
- `test_fmt.py`: money/date/int per locale; missing param raises.
- `test_verdict.py`: every branch.
- `test_compose.py`: from `fixtures/determination_breach.json` + `clauses.json` +
  `labels.json` with `FileCitationResolver` → matches `fixtures/report_en.json`
  (golden; regenerate deliberately with `--update-golden`).
- `test_era_vocab.py`: 2019 agreement → "landlord"; 2024 → "rental provider".
- `test_banned.py`.
- Determinism: compose twice → identical JSON.

## Tasks

- **RP1** `fmt.py`, `verdict.py` + tests.
- **RP2** `locales/en.yaml` for all current `required_message_keys` + parity scaffolding.
- **RP3** `compose.py` + golden test; `build_composer`.
- **RP4** `banned.py` + test; copy review pass (plain English, grade-8 reading level).
- **RP5** `locales/zh-Hans.yaml` + fluent review.

## Done when

`make test-report` green; `tests/architecture/test_message_keys.py` green; the web
report page renders `fixtures/report_en.json` and a real composed report identically.
