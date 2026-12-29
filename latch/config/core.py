"""Core settings: environment, database, object store, sentry. Owner: db / bundle A."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, SecretStr


class CoreSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    env: Literal["dev", "test", "prod"] = "dev"
    database_url: str = "postgresql+asyncpg://latch:latch@localhost:5433/latch"
    db_pool_size: int = 5
    object_store_endpoint: str | None = "http://localhost:9000"  # None = AWS default
    object_store_region: str = "ap-southeast-2"
    object_store_bucket: str = "latch-docs"
    object_store_key: SecretStr | None = SecretStr("latch")
    object_store_secret: SecretStr | None = SecretStr("latchlatch")
    sentry_dsn: SecretStr | None = None
    timezone: str = "Australia/Melbourne"  # used ONLY to compute assessment_date
