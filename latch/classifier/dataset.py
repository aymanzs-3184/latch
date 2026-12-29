"""Strict clause records and stable, leakage-free train/validation/test splits."""

import hashlib
import json
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from latch.contracts import ClauseCategory, Era, Risk

# public = a clause copied by a person from a public lease or forum post (source in notes).
Source = Literal["handwritten", "public", "organic", "synthetic"]
Split = Literal["train", "val", "test"]
NEAR_DUPLICATE = 0.8
TRAIN_END = 50
VAL_END = 75
MIN_HANDWRITTEN = 40


class ClauseRecord(BaseModel):
    """Training annotation; metadata never implies a legal conclusion."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    category: ClauseCategory
    risk: Risk
    era: Era
    source: Source
    author: str = Field(min_length=1)
    notes: str = ""
    human_verified: bool = False
    consent_reference: str | None = None
    secondary_author: str | None = None
    secondary_category: ClauseCategory | None = None
    secondary_risk: Risk | None = None

    @model_validator(mode="after")
    def check_provenance(self) -> Self:
        """Reject blank text, missing consent and incomplete second annotations."""
        if not self.text.strip() or not self.author.strip():
            raise ValueError("text and author must not be blank")
        if self.source == "organic" and not self.consent_reference:
            raise ValueError("organic clauses require a consent reference")
        second = (self.secondary_author, self.secondary_category, self.secondary_risk)
        if any(value is not None for value in second) and (
            any(value is None for value in second) or self.secondary_author == self.author
        ):
            raise ValueError("second annotation requires independent author and both labels")
        return self


def normalise(text: str) -> str:
    """NFKC and collapsed whitespace; preserve case for cased encoders."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def shingles(text: str) -> frozenset[str]:
    """Case-folded character 5-grams; short nonblank strings form one shingle."""
    text = normalise(text).casefold()
    return frozenset(text[i : i + 5] for i in range(max(1, len(text) - 4)))


def near_duplicate(left: str, right: str) -> bool:
    """Jaccard >=0.8, or equal case-folded normalised text."""
    a, b = shingles(left), shingles(right)
    return bool(a | b) and len(a & b) / len(a | b) >= NEAR_DUPLICATE


def split_for(record: ClauseRecord) -> Split:
    """Stable ID-hash split; synthetic examples can only enter training."""
    if record.source == "synthetic":
        return "train"
    bucket = int(hashlib.sha256(record.id.encode()).hexdigest(), 16) % 100
    return "train" if bucket < TRAIN_END else "val" if bucket < VAL_END else "test"


class PreparedData(BaseModel):
    """Kept records plus IDs excluded for review or duplication, without text logs."""

    model_config = ConfigDict(frozen=True)
    train: list[ClauseRecord]
    val: list[ClauseRecord]
    test: list[ClauseRecord]
    pending_ids: list[str]
    duplicate_ids: list[str]


def prepare(records: Sequence[ClauseRecord]) -> PreparedData:
    """Normalise/dedupe with test > validation > human train > synthetic priority."""
    ids = [record.id for record in records]
    if len(ids) != len(set(ids)):
        raise ValueError("annotation IDs must be unique")
    pending = [r.id for r in records if r.source != "synthetic" and not r.human_verified]
    eligible = [
        r.model_copy(update={"text": normalise(r.text)}) for r in records if r.id not in pending
    ]
    priorities = {"test": 0, "val": 1, "train": 2}
    eligible.sort(key=lambda r: (3 if r.source == "synthetic" else priorities[split_for(r)], r.id))
    kept: list[ClauseRecord] = []
    duplicates: list[str] = []
    for record in eligible:
        if any(near_duplicate(record.text, earlier.text) for earlier in kept):
            duplicates.append(record.id)
        else:
            kept.append(record)
    groups: dict[Split, list[ClauseRecord]] = {"train": [], "val": [], "test": []}
    for record in kept:
        groups[split_for(record)].append(record)
    return PreparedData(**groups, pending_ids=sorted(pending), duplicate_ids=sorted(duplicates))


def load_records(path: Path) -> list[ClauseRecord]:
    """Read UTF-8 JSONL; errors report only a line number, never clause content."""
    records = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(ClauseRecord.model_validate_json(line))
        except ValueError:
            raise ValueError(f"invalid annotation at line {line_number}") from None
    return records


def write_records(path: Path, records: Sequence[ClauseRecord]) -> None:
    """Write canonical JSONL; caller chooses a local, ignored output directory."""
    path.write_text("".join(r.model_dump_json() + "\n" for r in records), encoding="utf-8")


def data_sha(records: Sequence[ClauseRecord]) -> str:
    """Order-independent content hash pins the exact annotation snapshot."""
    canonical = [r.model_dump(mode="json") for r in sorted(records, key=lambda r: r.id)]
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def augment_train(
    data: PreparedData, rewrite: Callable[[str, Era], str], target_era: Era
) -> PreparedData:
    """Only training rows receive injected, provenance-marked vocabulary augmentation."""
    augmented = []
    for record in data.train:
        text = normalise(rewrite(record.text, target_era))
        if text != record.text and not any(
            near_duplicate(text, r.text) for r in [*data.val, *data.test]
        ):
            augmented.append(
                record.model_copy(
                    update={
                        "id": f"{record.id}:augment:{target_era}",
                        "text": text,
                        "era": target_era,
                        "source": "synthetic",
                        "human_verified": False,
                        "secondary_author": None,
                        "secondary_category": None,
                        "secondary_risk": None,
                    }
                )
            )
    return data.model_copy(update={"train": [*data.train, *augmented]})


def audit(data: PreparedData) -> dict[str, object]:
    """Report retained human-data targets and split support; never report model accuracy."""
    human = [r for r in [*data.train, *data.val, *data.test] if r.source == "handwritten"]
    issues = []
    counts: dict[str, dict[str, object]] = {}
    for category in ClauseCategory:
        rows = [r for r in human if r.category == category]
        reviewed = sum(r.risk == Risk.REVIEW for r in rows)
        eras = sorted({r.era.value for r in rows})
        counts[category.value] = {"total": len(rows), "review": reviewed, "eras": eras}
        if len(rows) < MIN_HANDWRITTEN or reviewed < len(rows) * 0.25:
            issues.append(f"{category}: requires >=40 handwritten rows and >=25% review")
        if Era.PRE_2021.value not in eras or not set(eras) - {Era.PRE_2021.value}:
            issues.append(f"{category}: requires pre-2021 and post-2021 examples")
    second = [r for r in human if r.secondary_author is not None]
    if not human or len(second) < len(human) * 0.2:
        issues.append("requires independent second annotation of >=20% of handwritten rows")
    split_counts: dict[str, dict[str, int]] = {}
    for name in ("train", "val", "test"):
        rows = getattr(data, name)
        split_counts[name] = dict(Counter(f"{r.category}:{r.risk}" for r in rows))
        expected = {f"{category}:{risk}" for category in ClauseCategory for risk in Risk}
        if set(split_counts[name]) != expected:
            issues.append(f"{name}: requires both risk labels in each category")
    return {
        "status": "ready" if not issues else "needs_human_data",
        "issues": issues,
        "handwritten": counts,
        "double_annotated": len(second),
        "splits": split_counts,
        "pending": len(data.pending_ids),
        "duplicates_removed": len(data.duplicate_ids),
    }
