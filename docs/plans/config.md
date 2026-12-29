# config.md — `latch/config/`

**Shared package, partitioned by file.** `__init__.py` is written once in Phase 0 and
then frozen. Each other file belongs to the folder it is named after; only that
folder's owner edits it. Rule: **additive only** — never rename or remove a key that
another folder reads (search for it first: `rg "settings\.<section>\.<key>"`).

Deviation from the architecture doc: settings files are split **per package**,
not per person, because people aren't assigned yet. It is equally conflict-free.

## Files

```
latch/config/
  __init__.py      Settings root + get_settings()          (frozen after Phase 0)
  core.py          env, database, object store, sentry, retention  (db/foundation owner)
  api.py           CORS/rate limits/upload limits           (api)
  jobs.py          worker concurrency, poll, sweeper        (jobs)
  extraction.py    model id, mode, samples, threshold        (extraction)
  rules.py         pack path, mode, allow_uncertified        (rules)
  legal.py         act id, versions index path               (legal)
  privacy.py       redaction toggles, retention              (privacy)
  retrieval.py     embedding model, k, rrf_k                 (retrieval)
  classifier.py    mode, artefact uri + sha, thresholds      (classifier)
  report.py        default locale, referral urls             (report)
  evaluation.py    thresholds path, fixture dirs             (evaluation)
  tests/test_settings.py
```

## `__init__.py` (Phase 0, frozen)

```python
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict
from .api import ApiSettings
from .classifier import ClassifierSettings
from .core import CoreSettings
from .evaluation import EvaluationSettings
from .extraction import ExtractionSettings
from .jobs import JobsSettings
from .legal import LegalSettings
from .privacy import PrivacySettings
from .report import ReportSettings
from .retrieval import RetrievalSettings
from .rules import RulesSettings

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LATCH_", env_nested_delimiter="__",
                                      env_file=".env", extra="ignore", frozen=True)
    core: CoreSettings = CoreSettings()
    api: ApiSettings = ApiSettings()
    jobs: JobsSettings = JobsSettings()
    extraction: ExtractionSettings = ExtractionSettings()
    rules: RulesSettings = RulesSettings()
    legal: LegalSettings = LegalSettings()
    privacy: PrivacySettings = PrivacySettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    classifier: ClassifierSettings = ClassifierSettings()
    report: ReportSettings = ReportSettings()
    evaluation: EvaluationSettings = EvaluationSettings()

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

__all__ = ["Settings", "get_settings"]
```

Each sub-settings class is a plain `pydantic.BaseModel` with `frozen=True` and
defaults that work for `env=dev`. Env var form: `LATCH_EXTRACTION__MODEL_ID=...`.

Tests construct settings explicitly — `Settings(core=CoreSettings(env="test", ...))` —
and never rely on the process environment. `get_settings.cache_clear()` in a fixture.

## Phase 0 contents of each file

```python
# core.py
class CoreSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    env: Literal["dev", "test", "prod"] = "dev"
    database_url: str = "postgresql+asyncpg://latch:latch@localhost:5433/latch"
    db_pool_size: int = 5
    object_store_endpoint: str | None = "http://localhost:9000"   # None = AWS default
    object_store_region: str = "ap-southeast-2"
    object_store_bucket: str = "latch-docs"
    object_store_key: SecretStr | None = SecretStr("latch")
    object_store_secret: SecretStr | None = SecretStr("latchlatch")
    sentry_dsn: SecretStr | None = None
    timezone: str = "Australia/Melbourne"      # used ONLY to compute assessment_date

# api.py
class ApiSettings(BaseModel):
    web_origin: str = "http://localhost:3000"
    rate_limit_checks_per_hour: int = 10       # per case AND per IP
    daily_check_budget: int = 500              # global circuit breaker on VLM spend
    presign_expiry_s: int = 600
    cookie_secure: bool = True

# jobs.py
class JobsSettings(BaseModel):
    concurrency: int = 4
    poll_interval_s: float = 1.0
    heartbeat_s: float = 10.0
    stale_after_s: float = 120.0
    max_attempts: int = 3

# extraction.py
class ExtractionSettings(BaseModel):
    mode: Literal["stub", "live", "record", "replay"] = "stub"
    provider: Literal["anthropic"] = "anthropic"
    model_id: str = ""                         # PINNED; changing it requires an eval run
    api_key: SecretStr | None = None
    samples: int = 3
    temperature: float = 0.2
    timeout_s: float = 60.0
    confidence_threshold: float = 0.85
    not_in_text_cap: float = 0.5
    prompt_version: str = "extract_v1"
    cassette_dir: Path = Path("latch/evaluation/fixtures/vlm")
    render_dpi: int = 200
    max_pages_to_model: int = 6
    tesseract_lang: str = "eng"

# rules.py
class RulesSettings(BaseModel):
    mode: Literal["stub", "real"] = "stub"
    pack_dir: Path = Path("latch/rules/pack")
    require_certified: bool = False               # True = machine_verified rules can't be enabled in prod

# legal.py
class LegalSettings(BaseModel):
    act_id: str = "rta1997vic"
    versions_index: Path = Path("latch/legal/data/versions.json")
    raw_dir: Path = Path("data/legal/raw")        # gitignored
    materialise_from_version: int = 1             # all versions since 1997; 98 = MVP-minimum
    sources_csv: Path = Path("latch/legal/data/sources.csv")

# privacy.py
class PrivacySettings(BaseModel):
    raw_retention_hours: int = 24
    derived_retention_days: int = 30              # redacted pages, extraction, clauses
    redact_addresses: bool = False                # D-decision pending
    ner_enabled: bool = False                     # Presidio/spaCy person detection in free text
    audit_retention_days: int = 365 * 7

# retrieval.py
class RetrievalSettings(BaseModel):
    enabled: bool = False
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384
    k: int = 8
    rrf_k: int = 60

# classifier.py
class ClassifierSettings(BaseModel):
    mode: Literal["stub", "baseline", "onnx"] = "stub"
    artefact_uri: str = ""                        # s3://… or local path
    artefact_sha256: str = ""                     # verified on load
    review_threshold: float = 0.8                 # tuned on validation for false-flag rate
    max_length: int = 256

# report.py
class ReportSettings(BaseModel):
    default_locale: Literal["en", "zh-Hans"] = "en"
    citation_excerpt_chars: int = 400
    referral_urls: dict[str, str] = {             # verify each URL before launch
        "cav": "https://www.consumer.vic.gov.au/housing",
        "rdrv": "https://www.vcat.vic.gov.au",
        "tenants_vic": "https://tenantsvic.org.au",
        "rtba": "https://rentalbonds.vic.gov.au",
    }

# evaluation.py
class EvaluationSettings(BaseModel):
    thresholds_path: Path = Path("latch/evaluation/thresholds.yaml")
    manifest_path: Path = Path("corpus/manifest.jsonl")
    corpus_out: Path = Path("corpus/out")
    organic_dir: Path = Path("data/organic")      # gitignored, real leases with consent
```

## Tests

`tests/test_settings.py`: defaults load with no env; nested env override works
(`monkeypatch.setenv("LATCH_EXTRACTION__SAMPLES", "5")`); `Settings` is frozen;
`SecretStr` values never appear in `repr(settings)`.

## Session prompt

"Implement `latch/config/` per `docs/plans/config.md`. Add each file's block to
`.env.example` under a `# --- <folder> ---` header."
