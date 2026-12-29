"""Rule-engine settings. Owner: rules. Legal values live in the YAML pack, never here."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict


class RulesSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    mode: Literal["stub", "real"] = "real"  # the YAML pack; "stub" = Phase 0 empty engine
    pack_dir: Path = Path("latch/rules/pack")
    # True = machine_verified rules can't be enabled in prod without a lawyer's certified_by.
    # Default False is a team decision (see DECISIONS.md).
    require_certified: bool = False
