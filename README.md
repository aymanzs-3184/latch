# Latch: AI lease checker for student renters

**Check a rental lease before you sign it.** Latch reads a Victorian residential lease from a
phone photo or PDF, checks it against the *Residential Tenancies Act 1997* (Vic) as it stood on
the lease's own dates, and tells a student renter, in plain English, what (if anything) is worth
acting on.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![AWS](https://img.shields.io/badge/AWS-EC2%20%C2%B7%20ALB%20%C2%B7%20S3-FF9900?logo=amazonwebservices&logoColor=white)

**[Live demo](https://latch.example.com)** · **[Repository](https://github.com/your-username/latch)** · **[Ayman on LinkedIn](https://www.linkedin.com/in/your-profile)**

<!-- Replace the three example links above. Add a screenshot or GIF of upload → report:
![Latch on a phone](docs/screenshot.png) -->

> University project at Monash University, July – November 2026, team of four.
> Founded and led by **Ayman Shashavali**, who also built the clause classifier, legal retrieval
> and privacy layer, integrated the system, and deployed it to AWS.

---

## Contents

- [Why Latch](#why-latch)
- [Features](#features)
- [How it works](#how-it-works)
- [System architecture](#system-architecture)
- [Tech stack](#tech-stack)
- [Deployment on AWS](#deployment-on-aws)
- [Key engineering decisions](#key-engineering-decisions)
- [Quality and testing](#quality-and-testing)
- [Run it locally](#run-it-locally)
- [Project structure](#project-structure)
- [My contributions](#my-contributions)
- [Team](#team)
- [Roadmap](#roadmap)

---

## Why Latch

Students, especially international students, often sign their first Australian lease in a hurry.
Most can't tell an unlawful bond, rent-in-advance or rent-increase term from a normal one, and
legal advice is slow and expensive.

Latch gives them a first check in minutes:

1. **Photograph or upload** the lease on a phone.
2. **Confirm** any value the app isn't sure it read correctly.
3. **Get a plain-English report**: what breaks the rules, what's worth asking the landlord about,
   and why.

**Early result:** two early users checked their own leases with Latch; one found a faulty bond
clause and the other a suspicious entry clause.

Latch points out what's worth checking. It is not legal advice.

## Features

| Feature | What it does |
|---|---|
| **Phone-first upload** | Several photos are stitched into one PDF in the browser, with rotation fixed and the file kept under 15 MB. PDFs and Word files work too. |
| **Privacy first** | Names, addresses, phone numbers and other personal details (17 detection patterns) are redacted from the text and page images before any AI model sees them. Raw uploads are deleted after one day. |
| **Reads 16 lease fields** | Rent and its period, bond, start and end dates, rent in advance, rent-increase terms, bond lodgement and more. |
| **Honest confidence** | The vision model reads each lease 3 times; each value is cross-checked against OCR text. Anything below 85 % confidence goes back to the renter to confirm instead of being guessed. |
| **Rules that know the date** | 9 legal rules in 31 effective-dated versions: bond maximum and lodgement, rent in advance, rent-increase frequency and notice, and the COVID-19 rent-increase suspension. |
| **Clause review** | Clauses are sorted into 7 categories (bond, rent increase, repairs, entry, fees, breaking the lease, other) and flagged when worth asking about. |
| **The right law, on the right date** | Hybrid search finds the section of the Act that was in force on the lease's date, across the 2021 reforms that renamed "tenant" to "renter". |
| **Lease comparison** | Compares an old and a renewed lease clause by clause, and shows how the earlier check's findings move. |
| **Safe wording** | The report's text is checked automatically so it never promises a legal outcome. |
| **Spend guards** | Upload limits per IP, check limits per case, and a daily circuit breaker on paid model calls. |

## How it works

The core design rule: **AI models only read the lease. A deterministic, tested rule engine is
the only part that decides.** A model can be fluent and wrong; a legal answer must be testable
and explainable. CI enforces the boundary: the rule engine can't import any model client.

```mermaid
flowchart TD
  A[Upload<br/>photos stitched to PDF, sent to S3] --> B[Render<br/>pages to images]
  B --> C[Redact<br/>personal details removed]
  C --> D[Extract 16 fields<br/>vision model x3 + OCR cross-check]:::model
  D --> E{Confidence<br/>at least 0.85?}
  E -- no --> F[Renter confirms<br/>on the review screen]
  F --> G
  E -- yes --> G[Classify clauses<br/>7 categories x risk]:::model
  G --> H[Rule engine decides<br/>law in force on the lease's dates]:::judge
  H --> I[Report<br/>plain English]
  classDef model fill:#fde8e1,stroke:#e8590c,stroke-width:2px
  classDef judge fill:#e3edfb,stroke:#1c6fd1,stroke-width:2px
```

Orange stages use AI models; the blue stage is plain, tested code. Each check runs as a
background job through these stages; if a value needs confirming, the job pauses at the gate
and resumes when the renter answers.

## System architecture

```mermaid
flowchart LR
  U[Browser<br/>phone or laptop] -->|HTTPS| WEB[Next.js frontend]
  WEB -->|/api proxy| API[FastAPI backend]
  API --> DB[(PostgreSQL 16 + pgvector<br/>data, search, job queue)]
  W[Background worker<br/>runs the pipeline] --> DB
  U -.->|presigned upload| S3[(S3<br/>lease files)]
  API --> S3
  W --> S3
  W --> LLM[Vision / language model]
```

- **Same-origin API.** The browser only talks to the Next.js site; `/api/*` is forwarded to the
  backend. The session cookie stays first-party, there's no CORS, and the API stays private.
- **Direct uploads.** Files go straight from the browser to S3 with a 10-minute signed URL that
  fixes the file's type and size; large files never pass through the servers.
- **One database for three jobs.** PostgreSQL stores the data, the pgvector search index and
  the job queue (`FOR UPDATE SKIP LOCKED`, `LISTEN/NOTIFY`), so there's no Redis or Celery to run.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15, React, TypeScript, Tailwind CSS, typed API client generated from OpenAPI, Playwright + axe |
| Backend | Python 3.12, FastAPI, Pydantic v2, Uvicorn |
| Data | PostgreSQL 16, pgvector, SQLAlchemy 2.0 (async) + asyncpg, Alembic |
| AI / ML | Vision-language model extraction, Tesseract OCR, zero-shot NLI (DeBERTa), MiniLM embeddings on ONNX Runtime, LLM classification, hybrid BM25 + vector retrieval |
| Quality | pytest + Hypothesis, mypy `--strict`, ruff, import-linter, ESLint, GitLab CI |
| Infrastructure | Docker, Docker Compose, AWS: EC2, Application Load Balancer, ACM, WAF, S3, IAM, Route 53, Systems Manager |

## Deployment on AWS

Latch runs in AWS Sydney (`ap-southeast-2`), so tenants' personal data stays in Australia. It's a
**three-tier deployment on EC2**: the web, API and database tiers each run on their own server,
behind an Application Load Balancer that handles HTTPS.

```mermaid
flowchart LR
  U[Browser] -->|HTTPS 443| ALB[Application Load Balancer<br/>ACM certificate + WAF]
  subgraph VPC[AWS VPC, Sydney]
    ALB -->|3000| WEB[web server<br/>EC2: Next.js]
    WEB -->|8000| API[api server<br/>EC2: FastAPI + worker]
    API -->|5432, TLS| DB[(db server<br/>EC2: Postgres + pgvector<br/>encrypted EBS disk)]
  end
  API -->|IAM role| S3[(S3 bucket<br/>lease files)]
  U -.->|presigned upload| S3
  DB -.->|nightly pg_dump| S3
  API --> LLM[Model provider]
```

Each arrow is the only way in: every server's security group accepts traffic only from the tier
in front of it, on one port.

### Decisions and reasons

| Decision | Why | Trade-off |
|---|---|---|
| **EC2 + Docker Compose** | The same containers as local development; easy to understand, debug and explain; low cost. | Servers to patch (automatic security updates are on). |
| **Three tiers on separate servers** | Isolation: the web server holds no secrets and can't reach the database. Each tier is sized for its job (small web and db servers, a bigger API server for OCR). | Each tier is still a single server, so this adds isolation, not failover. |
| **Application Load Balancer + ACM** | Free, auto-renewing TLS certificates; HTTP redirected to HTTPS; TLS 1.2+ only; health checks on the web server. | About US$20–25 a month even for one target. |
| **AWS WAF** | AWS-managed rules block common attacks and known-bad IPs before they reach a server. | About US$10 a month. |
| **S3 for lease files** | Browsers upload directly; files are encrypted, HTTPS-only, and deleted after one day by a lifecycle rule. The code is the same as with MinIO locally. | CORS and the CSP must list the bucket. |
| **Postgres in a container, on its own encrypted EBS disk** | Same image as development (pgvector included); data survives replacing the server; encrypted connection from the API server. | Backups and upgrades are managed by scripts, not by AWS. |
| **Private DNS (Route 53 private zone)** | Servers find each other as `api.latch.internal` and `db.latch.internal`; the web image bakes in a stable name. | One more console step. |
| **IAM roles, one per server** | No AWS keys anywhere. The web role has no permissions; the API role can use the documents bucket; the db role can only write backups. | — |
| **Session Manager instead of SSH** | No port 22 open; logins go through IAM and are logged. | Needs the SSM agent and role, which Ubuntu AMIs include. |
| **Sydney region** | Keeps personal information in Australia (Australian Privacy Principle 8). | — |

### Security at a glance

- HTTPS end to end for users; TLS between the API and database servers.
- Security groups chained by reference: internet → ALB (443) → web (3000) → api (8000) → db (5432).
- IMDSv2 required, encrypted EBS volumes, S3 Block Public Access and an HTTPS-only bucket policy.
- Containers run as non-root with all Linux capabilities dropped and `no-new-privileges`.
- The API trusts `X-Forwarded-For` only from inside the VPC, so per-IP limits see the real
  client and can't be spoofed.

### Operations

- **Deploys:** images are tagged with the git commit. The API server runs the database migration
  with the new code *before* restarting anything, and stops if it fails.
- **Rollback:** redeploy the previous commit with one command; its images are still on the server.
- **Backups:** nightly `pg_dump` from the database server to S3 (kept 30 days), plus a guarded
  restore script.
- **Cost:** roughly US$125–145 a month for the three servers, load balancer, WAF and storage.

Deployment files and step-by-step instructions: [`deploy/ec2-split/`](deploy/ec2-split/README.md)
(three servers) and [`deploy/ec2/`](deploy/ec2/README.md) (a cheaper single-server version).
A production-scale design with ECS Fargate, RDS Multi-AZ and Terraform is in
[`infra/terraform/`](infra/README.md) (designed, not yet deployed).

## Key engineering decisions

| Decision | Why |
|---|---|
| **Models read, rules decide** | Legal outcomes come only from code that can be tested line by line; a model error becomes a question to the renter, never a wrong legal claim. |
| **Everything effective-dated** | The Act changes. Rules and legal text carry validity periods, and an exclusion constraint in Postgres stops two versions of a section overlapping. |
| **FastAPI + Pydantic** | Async I/O, validation on every request, and an OpenAPI schema that generates the frontend's types, so API changes fail at compile time. |
| **Postgres as the job queue** | Jobs survive restarts and are inspectable with SQL; one fewer service to run and secure. |
| **Money as `Decimal`, legal dates as `date`** | No floating-point rounding in a legal threshold; no time-zone surprises on a legal date. |
| **Evidence-pinned rules** | Every rule is tied to its evidence file by SHA-256, checked at start-up and in CI. |
| **Frozen contracts, stubs from day one** | Four people (and AI coding agents) worked in parallel against typed interfaces; the whole pipeline ran end to end from the first week. |

## Quality and testing

| Measure | Value |
|---|---|
| Backend | 182 Python modules, about 21,700 lines |
| Automated tests | 987 Python test functions in 108 files, plus frontend unit and Playwright browser tests |
| CI | 11 GitLab CI jobs: lint, types, import rules, unit, database, migrations, architecture, integration, rule-evidence verification, web, browser tests |
| Static checks | `mypy --strict`, ruff, import-linter architecture contracts |
| Classifier evaluation | Frozen test set scored once, with bootstrap and Wilson confidence intervals |

## Run it locally

**You need:** Docker, [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you), Node 20+
with [pnpm](https://pnpm.io/), and GNU Make. On Windows, run `make` from Git Bash
(`winget install ezwinports.make`).

Run every command from the **repo root** (the folder with `Makefile` and `pyproject.toml`).
The Makefile runs the frontend commands inside `web/` for you.

### Quick start (stubs, no API key)

```bash
make setup      # install Python deps (uv) and frontend deps (pnpm in web/)
make dev-up     # Postgres on port 5433, MinIO on 9000 (console on 9001)
make migrate    # create the tables (alembic upgrade heads)
make check      # ruff + mypy + import-linter + unit tests
make e2e-stub   # a sample lease flows from upload to report through stubs
```

### The whole app, with the real pipeline

Stub mode ignores the uploaded file and returns a canned lease, so for a real check:

```bash
cp .env.example .env              # then switch on live extraction (see below)
make dev-up && make migrate
make legal-ingest legal-derive    # once, about 1.5 hours: the Act's text the report quotes
make api-dev                      # terminal 1: API on http://127.0.0.1:8000
make worker                       # terminal 2: the background job worker
make web-dev                      # terminal 3: the site on http://localhost:3000
make web-live-smoke               # optional: drives a browser through a sample lease
```

In `.env`, set:

```bash
LATCH_EXTRACTION__MODE=live
LATCH_EXTRACTION__PROVIDER=claude-cli        # or openai, with an OpenAI-compatible key
LATCH_EXTRACTION__MODEL_ID=claude-cli:claude-sonnet-5-5
LATCH_EXTRACTION__TEMPERATURE=1.0
LATCH_CLASSIFIER__MODE=llm
```

- `claude-cli` uses your Claude Code login (`claude` on your PATH), so no API key is needed.
- With `PROVIDER=openai`, also set `LATCH_EXTRACTION__API_KEY`.
- Keep `LATCH_API__COOKIE_SECURE=false` for plain `http://localhost`.
- Tests never read `.env`.
- Use synthetic documents only, not real leases, until the privacy review is signed off.

**Stop everything:** `Ctrl+C` in each terminal, then `make dev-down`.

### Where to run what

| Task | Where | Command |
|---|---|---|
| Everything above | repo root | `make …` |
| Frontend alone, without a backend | `web/` | `pnpm dev:mock` |
| Regenerate the frontend's API types | `web/` | `pnpm gen:api` |
| Frontend tests | `web/` | `pnpm test`, `pnpm e2e` |
| Server setup, deploys, rollbacks | `/opt/latch` on each server, as root | see [`deploy/ec2-split/`](deploy/ec2-split/README.md) |

## Project structure

```
.
├── latch/                 # Python backend (one package)
│   ├── api/               #   FastAPI app, routes, rate limits, S3 storage
│   ├── jobs/              #   Postgres job queue, worker, pipeline stages
│   ├── extraction/        #   rendering, OCR, vision-model extraction, confidence
│   ├── rules/             #   rule engine + effective-dated YAML rule pack
│   ├── classifier/        #   clause classifier (keywords, NLI, embeddings/ONNX, LLM)
│   ├── legal/             #   versioned corpus of the Act
│   ├── retrieval/         #   hybrid BM25 + pgvector search
│   ├── privacy/           #   redaction, retention, residency checks
│   ├── report/            #   plain-English report and wording checks
│   ├── comparison/        #   old vs new lease comparison
│   ├── evaluation/        #   evaluation harness and quality gate
│   ├── contracts/         #   typed interfaces shared between modules
│   └── db/                #   SQLAlchemy models and Alembic migrations
├── web/                   # Next.js frontend
├── corpus/                # evaluation documents and labels
├── rulegen/               # offline tool that builds rule evidence from legislation
├── tests/                 # cross-module integration and architecture tests
├── deploy/                # AWS EC2 deployment (one server and three servers)
├── infra/terraform/       # ECS + RDS design as code
├── docs/                  # plans, decision log, data and legal review notes
├── docker-compose.yml     # local Postgres + MinIO
└── Makefile               # setup, dev-up, migrate, check, e2e-stub, api-dev, worker, web-dev
```

## My contributions

**Ayman Shashavali, Founder & CEO (university project, team of four)**

- **Leadership.** Founded the project and led the team. Set the architecture and ways of
  working: four owned workstreams, frozen typed contracts, stub-first phased delivery, an
  append-only decision log, and rules for AI coding agents. Made the final calls on scope.
- **System design.** Led the "models read, rules decide" design, in which AI only extracts lease
  values and a tested, effective-dated rule engine makes every legal decision.
- **Clause classifier.** Built and evaluated keyword, zero-shot NLI, MiniLM-embedding (ONNX) and
  LLM approaches behind one interface. The frozen-test evaluation showed the embedding model
  missed every high-risk clause, so I shipped an LLM with a keyword fallback hardened against
  malformed responses.
- **Legal data and retrieval.** Built the versioned corpus of the Act and hybrid BM25 + pgvector
  retrieval that matches each finding to the section in force on the lease date.
- **Privacy.** Built redaction of personal details from lease text and page images before any
  model sees them, plus retention, log scrubbing and data-residency checks.
- **Integration and fixes.** Integrated the four workstreams into one working pipeline and fixed
  defects across modules.
- **Deployment.** Sole owner of the AWS deployment: production Docker images, the three-tier EC2
  setup, load balancer and HTTPS, WAF, S3, IAM, private DNS, backups and the deploy and rollback
  scripts.

## Team

| Name | Role |
|---|---|
| **Ayman Shashavali** | Founder & CEO, team lead |
| Tom Macauley | Team member |
| Luo | Team member |
| Fubin (Escano) | Team member |

## Roadmap

- Move the database to Amazon RDS for managed backups and failover, then run two web and API
  servers behind the load balancer.
- Build images in CI and push them to Amazon ECR instead of building on each server.
- Collect more human-verified clause labels, then retrain and re-evaluate the classifier.
- Broader user testing with student renters.

---

*Latch highlights lease terms worth checking. It is not legal advice.*
