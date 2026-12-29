# Bundle C English submission — Escano

Prepared 5 October 2026. Owner: Escano. This supersedes the local cumulative
95-file delivery for the purpose of a new GitLab submission. Historical packages
are preserved locally, but must not be stacked onto this patch.

## Implemented

- English upload, progress, field confirmation, reports and confirmed deletion.
- English file/camera controls and DD/MM/YYYY display; API requests use ISO dates.
- Deterministic report composition, scope disclosures and citation status warnings.
- Classifier data validation, deduplication, fixed splits, metrics and baseline tools.
- Explicit synthetic demo fixtures and browser/native tests.

The frontend demo was publicly verified on 4 October at
https://latch-english-online-demo.vercel.app/. It uses fixed synthetic reports,
does not analyse uploaded leases and is separate from the live backend.

## English policy and compatibility

The report composer loads only en.yaml. The existing shared port still accepts
its legacy locale argument, but every composed report declares locale=en and
uses English templates. No translation resources or language selector are shipped
in this C delta. Quoted input/evidence text is preserved, rather than translated.
Shared API types, contracts, settings and A/B/D code are unchanged. API/jobs owners
should review their locale validation and cache keys during integration; old
Chinese cached reports, if any, require handling by their owner. The web client
requests English and rejects a response declaring another language.

This policy follows Escano's current English-only requirement and supersedes the
older bilingual report/web plan within this submission. Reference plans are kept.

## Remaining work

- Reconcile this original-baseline patch with the team's current master/main.
- Review contract 1.1 timeline/citation changes with A/B; regenerate frontend types.
- Complete human annotations, formal model training, encoder/ONNX and comparison.
- Validate the real backend, database/storage, phone camera and HEIC behavior.

The 280 annotation slots are blank templates, not completed human training data.
Classifier factory defaults remain stub; baseline evaluation needs real audited
input and a checksum-pinned local artifact. No model accuracy is claimed here.

## Validation

See the submission package's VALIDATION.json for checks actually run on the English
candidate. Historical web/browser results from 4 October do not prove compatibility
with the newest remote branch. Full make check and make e2e-stub are not established.
Re-run the applicable checks after import into the latest team branch.
