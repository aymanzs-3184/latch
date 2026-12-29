"""Settings root. Frozen after Phase 0 — each package owns its own file in this folder.

Env var form: LATCH_<SECTION>__<KEY>, e.g. LATCH_EXTRACTION__MODEL_ID=...
"""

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
    model_config = SettingsConfigDict(
        env_prefix="LATCH_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
        frozen=True,
    )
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
    """Process-wide settings from the environment (and .env). Tests build Settings directly."""
    return Settings()


__all__ = ["Settings", "get_settings"]
