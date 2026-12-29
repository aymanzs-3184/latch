# Latch — Bundle C web client

The home page implements upload → progress → field confirmation → report → delete.
The website is English-only: there is no language selector or translation UI.
Upload and camera actions use English buttons and selection status, with hidden
native inputs so operating-system file-control labels are not shown on the page.
The system file-selection dialog still follows the operating system's language.
Displayed dates always use **DD/MM/YYYY**, independently of the browser's locale;
requests retain ISO `YYYY-MM-DD`. `/preview` is a separate report-design example.

## Run

Use the package manager version in package.json (pnpm 12.6.0). Validation here used
Node 24.19.0 and Python 3.12. Install with `pnpm install --frozen-lockfile`.

- `pnpm dev:mock`: the complete browser demo at http://localhost:3000. No Docker
  or API key is required. Use synthetic files only. A banner and a sample-report
  notice distinguish this from an assessment of an uploaded lease.
- `pnpm dev`: live same-origin `/api` requests, proxied to `API_ORIGIN` (default
  http://127.0.0.1:8000, the address uvicorn listens on). Set `OBJECT_STORE_ORIGINS` to comma-separated actual
  storage origins for the CSP (default http://localhost:9000).
- `pnpm build:mock && pnpm start`: production-style **demo** build.
- `pnpm build && pnpm start`: live build, with `NEXT_PUBLIC_API_MOCKS` unset/0.
  Rebuild when changing this public build-time variable. A mock build belongs in a
  separate, clearly labelled demo project, never the live lease-assessment service.

Mocks use in-memory metadata; no uploaded file bytes are retained or transmitted
to a server. Reloading a demo loses its cases. Reports are fixed examples and
do not change based on uploaded files or answers. The demo-only path selector
exercises successful, needs-input and failed cases; it is absent from a live build.

## Share the English demo online

`http://127.0.0.1:3100/` is accessible only on the computer running that server.
Host a dedicated demo project to share the same frontend with teammates.

For Vercel, copy this frontend source into a clean deployment folder (without
node_modules, .next, environment files or .vercel credentials), and copy
`vercel.demo.json` to `vercel.json` **in that deployment folder**. This explicitly
builds the browser demo and installs the pinned pnpm version with the existing lockfile.
Mock builds have no localhost API proxy or default localhost storage CSP origin.
The normal live build keeps its existing same-origin API configuration.

[Vercel Drop](https://vercel.com/docs/drop) accepts the frontend folder or a ZIP;
it does not require connecting the team's private GitLab repository or installing
the Vercel CLI. Sign in with the owner's account, create a dedicated project such
as `latch-escano-demo`, and deploy. Share the assigned production domain after
checking it in a signed-out browser. Deployment protection may restrict other URLs;
see [Vercel deployment protection](https://vercel.com/docs/deployment-protection).

Keep the English demo banner and fixed-report notice. This is a browser demo using
synthetic fixtures, not a deployed legal backend or a trained classifier. Updates
require a new deployment; the hosted site no longer depends on the owner's PC.

## Checks

- `pnpm gen:api`: generate types and receipt-date capability from the committed API.
- `pnpm typecheck`, `pnpm lint`, `pnpm test`, `pnpm build`.
- `pnpm e2e`: rebuilds the demo, then runs browser tests using Playwright. If Edge is already installed on Windows,
  set the environment variable `PLAYWRIGHT_CHANNEL` to `msedge` before running.

The date tests use Node native TypeScript stripping; use a Node release that supports
that flag. No global package installs are needed when using the existing Codex runtime.
In this Windows sandbox, pnpm's first build hit a Next telemetry-config rename error;
setting `$env:NEXT_TELEMETRY_DISABLED='1'` for the check process resolved it without
changing global configuration. The full `pnpm e2e` command was then validated.

`pnpm sync:fixtures` copies extraction fixtures from the current contracts. After
changing report templates, install the Python base dependencies and run
`python scripts/generate-report-preview.py` from this folder. Commit the regenerated
JSON samples together with template changes. They contain a synthetic citation fake;
see src/mocks/fixtures/provenance.json. Only the English report fixture is generated.
Report requests explicitly use `locale=en`; a response declaring another language
is rejected with an English error. Shared generated API types are unchanged.

## Live integration

The API snapshot (contract 1.1.0) accepts `bond_lodged_date`, so `pnpm gen:api`
generates `supportsBondLodgedDate = true` and the live build enables and sends the
RTBA receipt date. The date component and serializer still honour the generated
capability: if a future snapshot dropped the field, entry would be disabled and the
serializer would reject the date again. Do not assume the displayed
machine-verification example is real evidence.

Every API error `code` has an English message in `src/lib/flow-messages.ts`
(`errors`), including `rate_limited`, `over_budget`, `no_case`, `unknown_field`,
`invalid_request` and the mock-only `not_ready`. `tests/error-codes.test.mjs` reads
`latch/api/openapi.json`, the codes raised in `latch/api` and `latch/jobs`, and the
browser mocks, and fails if any of them would fall through to the generic message.

## Behavior and validation limits

Photos become one PDF with one page each. Normal JPEG bytes are preserved; images
requiring EXIF orientation handling and PNG/HEIC decoding use the browser decoder.
HEIC support depends on that decoder; a clear conversion message appears if it
cannot decode the image. Prepared size is capped at 15 MB, with a 2400px/0.85
JPEG retry for oversized photo PDFs. Mobile camera capture remains device-dependent.

Polling honours the API delay, pauses/aborts when hidden and backs off on connection
errors. Low-confidence fields remain unconfirmed until edited or checked. Dates
and money are validated before submission. Redacted image crops show the relevant
region; full-page views are available. Deletion uses an explicit confirmation dialog.
Errors show bounded user-facing messages instead of arbitrary server details.

The live PWA worker has no caching handler; lease bytes, images and reports are not
stored in browser storage. A stale demo worker is blocked before live API calls.
Manifest/security headers are present. Physical-phone camera/HEIC behavior, actual
PWA installation, Safari, PostgreSQL/MinIO and the real backend are still unverified.
Passing mock tests does not establish legal correctness or complete backend integration.

See ../docs/notes/2026-10-05-Escano-C-English-submission.md for the current
English submission scope and remaining group dependencies. The report composer
also renders English only; legacy locale arguments return reports marked en. Implementation references:
[typed API client](https://openapi-ts.dev/openapi-fetch/),
[MSW browser integration](https://mswjs.io/guides/integrations/browser),
[Next server/client webpack configuration](https://nextjs.org/docs/app/api-reference/config/next-config-js/webpack).
