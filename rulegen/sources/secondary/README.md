# Guidance snapshots for route C and V6

Dated copies of the Tier-3 guidance pages in `rulegen/secondary.yaml` (Consumer Affairs Victoria,
RTBA, Justice Connect), written by

    python -m rulegen snapshot        # or: make rulegen-snapshot

as `<source_id>/<YYYY-MM-DD>.html` plus `<YYYY-MM-DD>.json` (`url`, `fetched_at` UTC, `sha256`).
They are committed so V6 re-runs offline, and so anyone can see exactly what the guidance said on
the day the pack was checked. A snapshot whose bytes no longer match its recorded sha256 is ignored.

The fetcher honours each site's robots.txt, including `Crawl-delay` and `Visit-time`.
consumer.vic.gov.au asks for **03:00 to 08:45 UTC** (13:00 to 18:45 AEST, 14:00 to 19:45 AEDT), so run
`snapshot` inside that window. Outside it, nothing but robots.txt is requested. Sources with
`url: null` in `secondary.yaml` must be located first.

Guidance is a cross-check only: nothing here can become a value in the pack.
