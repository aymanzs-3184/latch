"""Report composer settings. Owner: report."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class ReportSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    default_locale: Literal["en", "zh-Hans"] = "en"
    citation_excerpt_chars: int = 400
    referral_urls: dict[str, str] = {  # verify each URL before launch
        "cav": "https://www.consumer.vic.gov.au/housing",
        "rdrv": "https://www.vcat.vic.gov.au",
        "tenants_vic": "https://tenantsvic.org.au",
        "rtba": "https://rentalbonds.vic.gov.au",
    }
