# C integration request: timeline and citation verification

Base: master archive commit `fe01cb2ecc34b1809de6524cc7e8c776eca2a4d4`.
Request only; no shared contract, engine or jobs edits are included in C's work.

The September 30 plans describe contract 1.1, but this master still has contract 1.0:

- `Citation` has required `pending_review: bool`; the engine maps both machine-verified
  and certified references to `False`, so C cannot distinguish these in live reports.
- Neither `TimelineInput` nor the shared timeline exposes `bond_lodged_date`.
- Jobs cannot forward this date, and the committed OpenAPI snapshot omits it.

Please confirm whether the approved changes already exist on Bundle B's latest branch.
If so, provide that commit/archive before we create a competing contract change.
Otherwise, use the shared-contract review process from the plans to update:

1. Citation verification (`pending`, `machine_verified`, `certified`) and the legacy
   reading property; preserve regulation instrument IDs.
2. Optional `bond_lodged_date` on HTTP and internal timelines, propagation through jobs,
   engine citations, fixtures and OpenAPI snapshot.
3. Interface checks that the receipt date reaches the lodgement rule and verification
   survives serialization and determination storage.

C's real composer supports the proposed status when exposed by a citation object.
Contract 1.0 non-pending references show **review status unknown**, never certified.
The RTBA component is preview-ready. Its live request helper rejects an unsupported
receipt date instead of silently losing it. Regenerate `web` types with `pnpm gen:api`
after the authoritative OpenAPI update.

Preview citations are explicit synthetic local fakes. They do not establish legal
verification or prove that contract 1.1 is integrated.

## Resolved (2026-10-17)
Contract 1.1.0 landed on 2026-10-05 (bundle B, I-001/I-002): `Citation.verification` with the `pending_review` read property, `act_id` for regulation instruments, and optional `bond_lodged_date` on `TimelineInput`/`Timeline`, forwarded by jobs and read by the lodgement rule. Logged in `docs/INTERFACES.md`. The web types were regenerated on 2026-10-17 (`pnpm gen:api`; `supportsBondLodgedDate = true`), so the live build now sends the receipt date.
