"""Worker settings. Owner: jobs."""

from pydantic import BaseModel, ConfigDict


class JobsSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    concurrency: int = 4
    poll_interval_s: float = 1.0
    heartbeat_s: float = 10.0
    stale_after_s: float = 120.0
    max_attempts: int = 3
