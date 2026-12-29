"""Stage 2 — the section corpus rulegen reads, built straight from the DOCX files on disk.

`docs/plans/rule_authoring.md` §3 stage 2 allows two ways in: through `latch.legal.store`
(Postgres) or through a JSONL export "if the DB isn't up". This module is the second way,
with one change worth knowing about: it re-parses the DOCX with
`latch.legal.extract_sections` instead of reading `python -m latch.legal export`, because
that export carries only `text_sha` and rulegen needs the **text** — to re-find a renumbered
provision, to follow a cross-reference, and to check a quote is verbatim (V2).

Parsing is the same code the database was loaded with, so a `text_sha` here equals the one in
`act_sections`. Nothing in rulegen therefore needs Postgres, and a re-run is byte-identical
(V13), which is the property the whole generator rests on.

Parsing is slow (~24 s for v114's 1006 sections), so every version is cached as JSON under
`rulegen/out/sections/<act_id>/<version_label>.json`, keyed by the DOCX's own sha256 and by
PARSER_VERSION. Change either and the cache entry is rebuilt.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

from latch.legal.extract_pdf import bridge, extract_sections_pdf
from latch.legal.extract_sections import PARSER_VERSION as LEGAL_PARSER_VERSION
from latch.legal.extract_sections import SectionRecord, extract_sections
from latch.legal.normalise import text_sha as compute_text_sha
from latch.legal.versions import VersionMeta, by_instrument, read_index, sort_versions
from rulegen.acquire import load_sources

log = logging.getLogger(__name__)

# The parser's own version (bumped in latch.legal.extract_sections when it or normalise change
# what they produce); a cache entry written by another version is re-parsed.
PARSER_VERSION: Final = LEGAL_PARSER_VERSION

ROOT: Final = Path(__file__).resolve().parent.parent
# "1" = parse PDF-only versions too (latch.legal.extract_pdf, P9.1). Off by default.
PDF_FALLBACK_ENV: Final = "LATCH_RULEGEN_PDF_FALLBACK"


@dataclass(frozen=True, slots=True)
class Section:
    """One section of one version, with the context the discovery stage needs."""

    act_id: str
    version_label: str
    section_id: str
    heading: str
    body: str
    part: str = ""
    division: str = ""

    @property
    def text(self) -> str:
        """Heading and body as one normalised block — what a quote is checked against."""
        return f"{self.heading}\n{self.body}"

    @property
    def text_sha(self) -> str:
        """The same sha256 `act_sections.text_sha` holds."""
        return compute_text_sha(self.heading, self.body)

    @property
    def key(self) -> tuple[str, str]:
        """(act_id, section_id) — identity across versions, matching `Target.key`."""
        return (self.act_id, self.section_id)

    @property
    def label(self) -> str:
        """`[rta1997vic s31 v098]` — how a section is labelled in an extraction prompt."""
        return f"{self.act_id} s{self.section_id} v{self.version_label}"


class CorpusError(Exception):
    """The corpus on disk cannot answer the question asked of it."""


class Corpus:
    """Every section of every version, read lazily and cached.

    Construct with `Corpus.open()`. Nothing here touches the network or the database.
    """

    def __init__(
        self,
        index: Sequence[VersionMeta],
        *,
        raw_dir: Path,
        cache_dir: Path,
        cessations: Mapping[str, date] | None = None,
    ) -> None:
        self._by_act: dict[str, list[VersionMeta]] = {
            act_id: sort_versions(group) for act_id, group in by_instrument(index).items()
        }
        self._raw_dir = raw_dir
        self._cache_dir = cache_dir
        # act_id -> the day the instrument stopped being law (exclusive), for a revoked set
        # of Regulations. `versions.json` leaves the last version of every instrument open,
        # because the version index cannot know the instrument was later revoked.
        self._cessations: dict[str, date] = dict(cessations or {})
        self._loaded: dict[tuple[str, str], dict[str, Section]] = {}
        # (act_id, version_label) -> section ids the parser saw more than once.
        self.duplicates: dict[tuple[str, str], list[str]] = {}

    @classmethod
    def open(
        cls,
        *,
        root: Path = ROOT,
        versions_index: Path | None = None,
        raw_dir: Path | None = None,
        cache_dir: Path | None = None,
        sources: Path | None = None,
    ) -> Corpus:
        """The corpus described by `latch/legal/data/versions.json` and `rulegen/sources.yaml`."""
        index_path = versions_index or root / "latch" / "legal" / "data" / "versions.json"
        if not index_path.is_file():
            raise CorpusError(f"no version index at {index_path}; run `latch.legal ingest` first")
        index = read_index(index_path)
        return cls(
            index,
            raw_dir=raw_dir or root / "data" / "legal" / "raw",
            cache_dir=cache_dir or root / "rulegen" / "out" / "sections",
            cessations=cessations(index, sources or root / "rulegen" / "sources.yaml"),
        )

    # ---- versions ---------------------------------------------------------------

    def instruments(self) -> list[str]:
        return sorted(self._by_act)

    def versions(self, act_id: str) -> list[VersionMeta]:
        """Every version of one instrument, oldest first."""
        return list(self._by_act.get(act_id, ()))

    def cessation(self, act_id: str) -> date | None:
        """The day this instrument stopped being law, if it was revoked."""
        return self._cessations.get(act_id)

    def version_on(self, act_id: str, on: date) -> VersionMeta | None:
        """The version of `act_id` in force on `on`, or None if the instrument isn't yet
        (or is no longer) in force. `effective_to` and the cessation date are exclusive."""
        group = self._by_act.get(act_id)
        if not group:
            return None
        ceased = self._cessations.get(act_id)
        if ceased is not None and on >= ceased:
            return None
        i = bisect_right([v.effective_from for v in group], on) - 1
        if i < 0:
            return None
        found = group[i]
        if found.effective_to is not None and on >= found.effective_to:
            return None
        return found

    def commencement_dates(self, act_ids: Iterable[str] | None = None) -> list[date]:
        """Every date on which one of these instruments commenced a new version, sorted.

        These are the only dates on which a rule's source text can change, so they are the
        candidate grid the discovery stage walks.
        """
        wanted = set(act_ids) if act_ids is not None else set(self._by_act)
        dates = {v.effective_from for act in wanted for v in self._by_act.get(act, ())}
        # A revocation date is a change point too: it is the day a provision stops existing.
        # In practice it coincides with the revoking instrument's commencement, but adding it
        # explicitly means the grid is right even if the two ever differ.
        dates |= {d for act, d in self._cessations.items() if act in wanted}
        return sorted(dates)

    def versions_commencing_on(self, on: date) -> dict[str, str]:
        """{act_id: version_label} for the instruments whose new version starts on `on`."""
        return {
            act_id: v.version_label
            for act_id, group in self._by_act.items()
            for v in group
            if v.effective_from == on
        }

    # ---- sections ---------------------------------------------------------------

    def sections(self, act_id: str, version_label: str) -> Mapping[str, Section]:
        """{section_id: Section} for one version. Empty for a PDF-only version unless
        `LATCH_RULEGEN_PDF_FALLBACK=1` (P9.1).

        Since parser version 2 the parser itself stores a repeated number as `38I-2` (P9.2,
        `iola1984vic` has two s 38I), so duplicates no longer reach here; if one ever does,
        the **first** is kept and the id is recorded in `self.duplicates`.
        """
        key = (act_id, version_label)
        cached = self._loaded.get(key)
        if cached is not None:
            return cached

        meta = self._meta(act_id, version_label)
        records = self._records(meta)
        sections: dict[str, Section] = {}
        duplicates: list[str] = []
        for record in records:
            if record.section_id in sections:
                duplicates.append(record.section_id)
                continue
            sections[record.section_id] = Section(
                act_id=act_id,
                version_label=version_label,
                section_id=record.section_id,
                heading=record.heading,
                body=record.body,
                part=record.part,
                division=record.division,
            )
        if duplicates:
            self.duplicates[key] = sorted(set(duplicates))
            log.warning(
                "%s v%s: %d section id(s) appear twice (%s); keeping the first of each",
                act_id,
                version_label,
                len(set(duplicates)),
                ", ".join(sorted(set(duplicates))[:5]),
            )
        self._loaded[key] = sections
        return sections

    def shas(self, act_id: str, version_label: str) -> dict[str, str]:
        """{section_id: text_sha} for one version."""
        return {sid: s.text_sha for sid, s in self.sections(act_id, version_label).items()}

    def section_on(self, act_id: str, section_id: str, on: date) -> Section | None:
        """The text of one provision as it stood on `on`."""
        meta = self.version_on(act_id, on)
        if meta is None:
            return None
        return self.sections(act_id, meta.version_label).get(section_id)

    def source_path(self, act_id: str, version_label: str) -> Path | None:
        """The authorised file one version was parsed from, or None if it is not on disk."""
        try:
            path = self._raw_dir / self._meta(act_id, version_label).filename
        except CorpusError:
            return None
        return path if path.is_file() else None

    # ---- internals --------------------------------------------------------------

    def _meta(self, act_id: str, version_label: str) -> VersionMeta:
        for version in self._by_act.get(act_id, ()):
            if version.version_label == version_label:
                return version
        raise CorpusError(f"{act_id} has no version {version_label} in the index")

    def _records(self, meta: VersionMeta) -> list[SectionRecord]:
        """Parse one version, or read the cached parse if the DOCX hasn't changed."""
        path = self._raw_dir / meta.filename
        if not path.is_file():
            raise CorpusError(f"{meta.act_id} v{meta.version_label}: missing file {meta.filename}")
        if path.suffix.lower() != ".docx":
            if os.environ.get(PDF_FALLBACK_ENV) == "1":
                return self._pdf_records(meta, path)
            log.warning(
                "%s v%s: %s is PDF-only; no sections (set %s=1 for the PDF fallback)",
                meta.act_id,
                meta.version_label,
                meta.filename,
                PDF_FALLBACK_ENV,
            )
            return []

        cache = self._cache_dir / meta.act_id / f"{meta.version_label}.json"
        file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        hit = self._read_cache(cache, file_sha)
        if hit is not None:
            return hit

        log.info("parsing %s v%s (%s)", meta.act_id, meta.version_label, meta.filename)
        records = extract_sections(path)
        self._write_cache(cache, file_sha, records)
        return records

    def _pdf_records(self, meta: VersionMeta, path: Path) -> list[SectionRecord]:
        """A PDF-only version through `latch.legal.extract_pdf`, bridged to the next version.

        Opt-in (`LATCH_RULEGEN_PDF_FALLBACK=1`, P9.1): reaching back before 2011 creates rule
        intervals that need new route A/B readings, so the default corpus starts at the first
        DOCX version. Bridging is what `latch.legal ingest` does, so text_shas still agree.
        """
        cache = self._cache_dir / meta.act_id / f"{meta.version_label}.pdf.json"
        file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        records = self._read_cache(cache, file_sha)
        if records is None:
            log.info("parsing %s v%s (%s, PDF)", meta.act_id, meta.version_label, meta.filename)
            records = extract_sections_pdf(path)
            self._write_cache(cache, file_sha, records)
        group = self._by_act[meta.act_id]
        later = [v for v in group if v.sort_key > meta.sort_key]
        if later:
            records, _ = bridge(records, self._records(later[0]))
        return records

    @staticmethod
    def _read_cache(cache: Path, file_sha: str) -> list[SectionRecord] | None:
        if not cache.is_file():
            return None
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("unreadable section cache %s; reparsing", cache)
            return None
        if (
            payload.get("file_sha256") != file_sha
            or payload.get("parser_version") != PARSER_VERSION
        ):
            return None
        return [
            SectionRecord(
                section_id=row["section_id"],
                heading=row["heading"],
                body=row["body"],
                part=row.get("part", ""),
                division=row.get("division", ""),
            )
            for row in payload["sections"]
        ]

    @staticmethod
    def _write_cache(cache: Path, file_sha: str, records: Sequence[SectionRecord]) -> None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "parser_version": PARSER_VERSION,
            "file_sha256": file_sha,
            "sections": [
                {
                    "section_id": r.section_id,
                    "heading": r.heading,
                    "body": r.body,
                    "part": r.part,
                    "division": r.division,
                }
                for r in records
            ],
        }
        # Written to a temporary file and moved into place, so a reader never sees half a
        # cache entry. newline="\n" so the bytes are the same on Windows and in CI.
        tmp = cache.with_suffix(f".{os.getpid()}.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1, sort_keys=False)
            handle.write("\n")
        tmp.replace(cache)


def principal_acts(sources: Path) -> dict[str, str]:
    """{regulation id: the Act it is made under} from `sources.yaml`.

    This is what "section 31 of the Act" resolves to inside a regulation. Without it the
    reference hop would try every Act in the corpus and reach, for instance, s 31 of the
    *Interpretation of Legislation Act 1984* — a real provision, about something else.
    """
    return {
        s.instrument_id: s.principal_act
        for s in load_sources(sources)
        if s.principal_act is not None
    }


def regulation_ids(sources: Path) -> list[str]:
    """Tier-1 regulation instruments: where "the prescribed amount" can be prescribed."""
    return [
        s.instrument_id for s in load_sources(sources) if s.kind == "regulation" and s.tier == 1
    ]


def cessations(index: Sequence[VersionMeta], sources: Path) -> dict[str, date]:
    """{act_id: the day it was revoked} for the instruments `sources.yaml` says were revoked.

    The date is the revoking instrument's **first** commencement, taken from the version
    index — never from a model and never written down by hand, which is what V8 requires of
    every date in the pack. `rulegen/verify/dates.py` then checks the claim against the
    revoking instrument's own revocation provision.
    """
    first_commencement: dict[str, date] = {}
    for version in index:
        current = first_commencement.get(version.act_id)
        if current is None or version.effective_from < current:
            first_commencement[version.act_id] = version.effective_from

    out: dict[str, date] = {}
    for source in load_sources(sources):
        if source.revoked_by is None:
            continue
        when = first_commencement.get(source.revoked_by)
        if when is None:
            log.warning(
                "%s is marked revoked_by %s, which is not in the version index; treating it "
                "as still in force",
                source.instrument_id,
                source.revoked_by,
            )
            continue
        out[source.instrument_id] = when
    return out


__all__ = [
    "PARSER_VERSION",
    "Corpus",
    "CorpusError",
    "Section",
    "cessations",
    "principal_acts",
    "regulation_ids",
]
