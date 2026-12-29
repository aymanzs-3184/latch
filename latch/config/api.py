"""API settings. Owner: api."""

from pydantic import BaseModel, ConfigDict


class ApiSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    web_origin: str = "http://localhost:3000"
    rate_limit_checks_per_hour: int = 10  # per case, counted from jobs (survives restarts)
    rate_limit_documents_per_hour: int = 20  # per client IP, in memory (resets on deploy)
    daily_check_budget: int = 500  # global circuit breaker on VLM spend, rolling 24 h
    # Header holding the real client IP when a proxy sits in front (e.g. "Fly-Client-IP",
    # "X-Real-IP"). Only set it if that proxy overwrites the header: otherwise a client can
    # send any value and dodge the per-IP limit. None = the TCP peer address.
    client_ip_header: str | None = None
    presign_expiry_s: int = 600
    cookie_secure: bool = True
