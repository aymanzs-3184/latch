# Taking Latch to production on Docker Desktop

A plan for running Latch for real users on one machine with Docker Desktop: what to build,
what to configure, what people must decide first, and when to move off Docker Desktop.
Nothing in this file has been built yet. `RUNNING.md` covers local development.

## 1. Short answer

Docker Desktop can run Latch for a **pilot**: a few dozen real users, one machine,
best-effort uptime. It is a developer tool, not a server:

- the machine sleeps, Windows Update restarts it, and one disk holds everything;
- there is no failover, and an outage lasts until someone notices;
- Docker's licence is free for education and small organisations, but larger organisations
  need a paid subscription.

The work is not wasted, though. Everything below (images, a `compose.prod.yml`, settings,
backups) runs unchanged with Docker Engine on a Linux VM in Sydney. **Build it on Docker
Desktop now, and move to a VM** once the pilot works or uptime starts to matter (§8). The
existing Fly.io/Vercel plan in `docs/plans/github.md` stays an option for that move.

## 2. Gates before any real lease goes in

These are decisions for people, not code. The app runs without them, but real tenants should
not use it until each one is settled.

| Gate | Where it stands | Who / what |
|---|---|---|
| Legal review of the rules | 14 of 16 rule versions are enabled. The 4 in force today are `certified` by a team member (Tom), and the 10 historical ones are only `machine_verified` (checked against the Act by AI). None has been reviewed by a lawyer, and the report says so. | Decide whether a lawyer signs off first. With `LATCH_RULES__REQUIRE_CERTIFIED=true`, prod **refuses to start** while any enabled version lacks `certified_by`, so the 10 historical versions must be certified or turned off in `rulegen/` first |
| Privacy, APP 8 (D26) | Redacted pages go overseas: OpenRouter → OpenAI, in the US. This is disclosed in `docs/PRIVACY.md` §6 and on the upload page. | A person approves the copy. In OpenRouter's privacy settings, turn off prompt logging and allow only zero-data-retention providers |
| Report wording | `en.yaml` has `review_status: ai_reviewed`, `human_review: pending` | A person reads every message once |
| Classifier labels | 70 test clauses checked by one person; the 280 annotation slots are empty (P6.1) | Labelling, or accept the "worth asking" tags as indicative |
| Quality gate | Thresholds are a draft, and there is no recorded baseline (P3.4, P5.2) | Record GPT-5.4 on the corpus, review the thresholds, store a baseline |
| Legislation licence | Not yet confirmed in writing (P9.3) | Email the copyright holder |

## 3. Target setup on one machine

```
 Internet ──> Cloudflare Tunnel (cloudflared container, TLS at Cloudflare, no open router ports)
                 │ latch.example.com                 │ storage.example.com
                 ▼                                   ▼
            ┌─────────┐  /api/* (same origin, D9)  ┌─────────┐
            │  web    │ ─────────────────────────> │  api    │──┐
            │ Next.js │                            │ uvicorn │  │
            └─────────┘                            └─────────┘  │      ┌──────────────┐
                                                   ┌─────────┐  ├────> │ db  pgvector │
                                                   │ worker  │──┤      └──────────────┘
                                                   │ jobs +  │  │      ┌──────────────┐
            browser PUT/GET (presigned) ─────────> │ purge   │  └────> │ minio        │
                                                   └────┬────┘         └──────────────┘
                                                        └──> OpenRouter (GPT-5.4) over HTTPS
```

`compose.prod.yml` services:

| Service | Image | Notes |
|---|---|---|
| `db` | `pgvector/pgvector:pg16` | Named volume; **no published port** |
| `minio` + `minio-init` | `pgsty/minio` (D13) | `raw/` expires after 1 day (already in `docker-compose.yml`); console port not published |
| `migrate` | app image | One-shot: `alembic upgrade heads`; `api` and `worker` wait for it with `depends_on: service_completed_successfully` |
| `api` | app image | `uvicorn latch.api.main:app --host 0.0.0.0 --port 8000`; health check on `/healthz` |
| `worker` | app image | `python -m latch.jobs`. **Must always run**: it also runs the hourly purge that the privacy promise depends on |
| `web` | web image | `next start`, built with `API_ORIGIN=http://api:8000` |
| `cloudflared` | `cloudflare/cloudflared` | Public HTTPS without opening ports on your home router; hides your IP |
| `backup` | `postgres:16` + cron | Nightly `pg_dump` (§6) |

Every service gets `restart: unless-stopped` and log rotation
(`logging: { driver: json-file, options: { max-size: 10m, max-file: "5" } }`).

## 4. Code and config work

### 4.1 App image: `deploy/Dockerfile`

- Base `python:3.12-slim`. Install `tesseract-ocr` (photos and scans need OCR), plus
  `libglib2.0-0` if OpenCV asks for it. Word uploads don't need LibreOffice here: add the
  `gotenberg` service from `docker-compose.yml` to `compose.prod.yml` (no published port)
  and set `LATCH_EXTRACTION__DOCX_CONVERTER_URL=http://gotenberg:3000` on the worker (D28).
- `uv sync --frozen --no-dev --group extraction --group classifier --group privacy`. That is
  enough for llm mode with NER on. Leave out torch, `retrieval`, `rulegen` and `corpus`.
- Copy `latch/`, `alembic.ini`, `pyproject.toml`, `uv.lock`. The rule pack, locales and
  legal snapshot are inside `latch/`.
- Run as a non-root user. No secrets in the image.
- The Claude CLI isn't in the image: production uses the OpenRouter key.

### 4.2 Web image: `web/Dockerfile`

- `node:22-slim`. `pnpm install --frozen-lockfile && pnpm build`, then `next start`.
- `API_ORIGIN` and `OBJECT_STORE_ORIGINS` are read by `next.config.ts` when the app is
  **built** (into the proxy rules and the CSP header). Pass them as build args:
  `API_ORIGIN=http://api:8000`, `OBJECT_STORE_ORIGINS=https://storage.example.com`.
  Leave `NEXT_PUBLIC_API_MOCKS` unset: a mock build must never serve real users.

### 4.3 The one real code change: a public object-store URL

The browser uploads the lease **straight to MinIO** with a presigned URL, and loads the
redacted page images the same way. `latch/api/storage.py` signs those URLs with
`LATCH_CORE__OBJECT_STORE_ENDPOINT`, the same endpoint the API uses to reach MinIO. Inside
compose that is `http://minio:9000`, which a phone can't resolve, and the signature covers
the host, so the URL can't simply be rewritten afterwards.

Fix: add `object_store_public_endpoint: str | None` to `CoreSettings`. When it is set, sign
presigned URLs with a second boto3 client pointed at it, and keep using the internal client
for `head`/`get`/`put`/`delete`. This is a small change, but `latch/config/` is shared, so it
needs the two-approval process. Add a test that a presigned URL carries the public host. Also
set MinIO's CORS to allow only the web origin (`MINIO_API_CORS_ALLOW_ORIGIN`).

Stopgap without the code change: point the API at `https://storage.example.com` too, so its
own traffic goes out through the tunnel and back. That is slower but works.

### 4.4 Production settings: `.env.prod`

Keep this file out of git (`.env.*` is already ignored) and pass it with `env_file:`. Only
what differs from `.env`:

```ini
LATCH_CORE__ENV=prod                       # refuses to start with any stub; hides /docs
LATCH_CORE__DATABASE_URL=postgresql+asyncpg://latch:<long random>@db:5432/latch
LATCH_CORE__OBJECT_STORE_ENDPOINT=http://minio:9000
LATCH_CORE__OBJECT_STORE_PUBLIC_ENDPOINT=https://storage.example.com   # after §4.3
LATCH_CORE__OBJECT_STORE_KEY=<random>      # not latch / latchlatch
LATCH_CORE__OBJECT_STORE_SECRET=<random>
LATCH_CORE__SENTRY_DSN=https://...         # errors; the app already scrubs document text

LATCH_API__WEB_ORIGIN=https://latch.example.com
LATCH_API__COOKIE_SECURE=true              # needs HTTPS end to end at the browser
LATCH_API__CLIENT_IP_HEADER=Cf-Connecting-Ip   # set by Cloudflare; see the note below
LATCH_API__DAILY_CHECK_BUDGET=200          # cap: 200 x ~$0.09 = ~$18/day worst case

LATCH_EXTRACTION__API_KEY=sk-or-v1-...     # a separate OpenRouter key for production
# provider / base URL / model / max tokens and the classifier lines: as in .env

LATCH_CLASSIFIER__LLM_CASSETTE_DIR=/data/llm-cache   # a writable volume, see the note below

LATCH_PRIVACY__NER_ENABLED=true            # D26 recommends it in prod (~17 s extra start-up)
LATCH_PRIVACY__OVERSEAS_MODEL_PROCESSING=disclosed
# LATCH_RULES__REQUIRE_CERTIFIED=true      # only after every enabled version is certified (§2), or prod won't start
```

- **Classifier answer cache:** the llm classifier saves each answer (clause ids and labels
  only, no lease text) to `LLM_CASSETTE_DIR`, by default inside `latch/`. In a read-only or
  non-root image that write fails, and the classifier then **throws away GPT's answer and
  falls back to keywords** without an error. Point it at a writable volume, as above.
- Give the production OpenRouter key a **credit limit** in OpenRouter's dashboard as well:
  a hard spending stop the app can't override.
- **Client IP:** the per-IP upload limit trusts `CLIENT_IP_HEADER` only if the proxy
  overwrites it. Cloudflare overwrites `Cf-Connecting-Ip`, but the request then passes
  through the Next.js proxy, so check once in the API logs that the header still arrives.
  If it doesn't, leave the setting empty: the per-case and daily limits still apply.
- Docker Desktop secrets are files on the same disk. That's acceptable for a pilot; on a VM,
  use Docker secrets or the cloud's secret store.

### 4.5 Data to load once

- `migrate` creates the tables.
- **Legal text for citations:** don't re-run the 1.5-hour ingest. Copy the three tables from
  the dev database, which passed `legal verify`:
  ```
  docker exec dte203-db-1 pg_dump -U latch -d latch -t act_versions -t act_sections -t section_intervals --data-only > legal.sql
  docker compose -f compose.prod.yml exec -T db psql -U latch -d latch < legal.sql
  ```
  Then check that the row counts match the dev database (today: 164 versions, 66,607 sections,
  3,214 intervals). `latch.legal verify` also reads the raw legislation files, which aren't in
  the image, so run it on the dev machine instead.

## 5. Exposing it safely from a home or uni machine

- **Cloudflare Tunnel** (free; needs a domain on Cloudflare, about A$15–25 a year): the
  `cloudflared` container dials out, so no router ports open, TLS is automatic and your IP
  stays hidden. Two public hostnames: `latch.example.com → web:3000` and
  `storage.example.com → minio:9000`. Nothing else is public.
- Leave out `ports:` on `db`, `minio`, `api` and `worker` in `compose.prod.yml`. For admin
  access, bind to `127.0.0.1` only.
- Machine settings: never sleep on AC power; start Docker Desktop on login; give WSL2 enough
  memory (`%UserProfile%\.wslconfig`: `memory=6GB` or more, since NER and OCR use RAM); keep at
  least 20 GB of disk free.
- Uni network rules may forbid hosting a public service. Check before using a campus machine.

## 6. Backups that keep the privacy promise

- Nightly `pg_dump` of the database (compressed) to a second location: another disk, or
  encrypted cloud storage.
- **Backups must expire too.** The app deletes documents after 30 days and raw uploads after
  1 day. A backup kept for a year would break that promise, so keep no more than 30 days of
  dumps and say so in `docs/PRIVACY.md`.
- MinIO needs no backup: raw files expire in a day, and redacted pages can be lost (a student
  just re-checks).
- Test a restore once before launch: an untested backup isn't a backup.

## 7. Running it

**Monitoring**

- Sentry (`LATCH_CORE__SENTRY_DSN`) for errors.
- A free uptime check (e.g. UptimeRobot) on `https://latch.example.com/api/healthz`.
- `docker compose logs -f worker` for the pipeline: JSON lines with job ids, never document
  text.
- Watch for `classifier_llm_fallback` (the LLM failed and keywords were used), `vlm_unavailable`
  and `over_budget`.

**Releasing a new version**

1. On a dev machine, run `make check`, `make e2e-stub` and `make ci-local`, plus
   `make web-live-smoke` against the local stack.
2. Build both images tagged with the git commit (`latch-app:<sha>`, `latch-web:<sha>`).
3. `pg_dump` (§6), then `docker compose -f compose.prod.yml up -d`; `migrate` runs first.
4. Smoke test production with a **synthetic** lease (the fixture PDF), then delete it.
5. **Rollback:** start the previous tag. If a migration changed tables, restore the dump from
   step 3. Write migrations so they only add things, which makes this rare.

**Security checklist**

- Production starts only with `LATCH_CORE__ENV=prod`, which refuses stubs and hides `/docs`.
- The cookie is `Secure` (needs HTTPS), and the CSP headers are already in `next.config.ts`.
- Strong random passwords for Postgres and MinIO; neither is published.
- Images run as non-root; rebuild monthly for security patches.
- A separate OpenRouter key for production, with a credit limit and data retention off.

## 8. Phased plan

| Phase | Work | Done when |
|---|---|---|
| **1. Containerise** (1–2 sessions) | `deploy/Dockerfile`, `web/Dockerfile`, `compose.prod.yml`, the public-endpoint setting (§4.3) with a test, `.env.prod.example` | `docker compose -f compose.prod.yml up` on Docker Desktop serves `https://latch.localhost` (Caddy `tls internal` for local HTTPS) with `ENV=prod`, and `make web-live-smoke` passes against it |
| **2. Expose and operate** (1 session + accounts) | Domain and Cloudflare Tunnel, Sentry, uptime check, backup container and a restore drill | A phone on mobile data completes upload → report → delete; a restore has been tested |
| **3. People gates** (§2) | Legal, privacy copy, report copy, licence, OpenRouter retention settings | Each gate has a name and a date in `docs/DECISIONS.md` |
| **4. Pilot** | Invite a small group; watch costs, errors and confidence-check rates | Two weeks without unexplained failures |
| **5. Move off Docker Desktop** | Same compose on a Linux VM in Sydney (Docker Engine), or the Fly.io/Vercel plan | Uptime needed beyond "while the laptop is on", or more than a handful of users |

## 9. Costs (approximate)

| Item | Cost |
|---|---|
| OpenRouter GPT-5.4 | Measured: ~$0.08 per 3-page lease (3 readings) + ~$0.005 tagging, ~$0.03 per single photo; capped by `DAILY_CHECK_BUDGET` and the key's credit limit |
| Cloudflare Tunnel, Sentry free tier, UptimeRobot free tier | $0 |
| Domain | ~A$15–25 per year |
| Docker Desktop | Free for education and small organisations |
| Later: a small Sydney VM | Typically tens of dollars a month |
