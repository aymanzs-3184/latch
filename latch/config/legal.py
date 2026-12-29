"""Legal corpus settings. Owner: legal."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict


class LegalSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    act_id: str = "rta1997vic"
    versions_index: Path = Path("latch/legal/data/versions.json")
    raw_dir: Path = Path("data/legal/raw")  # gitignored
    materialise_from_version: int = 1  # all versions since 1997; 98 = MVP-minimum
    sources_csv: Path = Path("latch/legal/data/sources.csv")
    # True = resolve citations from the committed sections_snapshot.jsonl instead of the
    # database, so report tests and the evaluation harness need no Postgres.
    use_snapshot: bool = False
