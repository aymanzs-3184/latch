"""RG1 — fetch the legal instruments every rule value is built from.

Stage 1 of the pipeline in docs/plans/rule_authoring.md §3. Reads `rulegen/sources.yaml`,
discovers each instrument's version list from its version-history page, and saves one file
per version as `data/legal/raw/<instrument_id>/vNNN.<ext>`, plus a row per file in
`latch/legal/data/sources.csv`.

Three things this module refuses to guess, all of them learned the hard way against the
live site on 2026-10-01:

1. **Download URLs.** The current Act file is
   `…/a05e8062-8831-3533-9799-87cc6ca1fb78_97-109a055.docx` — a UUID prefix and a code that
   tracks neither the version nor its date. Every link is read off the version page.
2. **Version numbering.** The Act's versions run 010-114 with 17 numbers missing and one
   lettered version (079A), so a version number is an identifier, not a counter.
3. **Which document on the page is the instrument.** Older pages also offer an
   "Information Notice" (`…ac.NNN.DOCX`). It is not the Act, and it is listed first.

Politeness: one request every `CRAWL_DELAY` seconds, a User-Agent that says who we are, and
`robots.txt` consulted for every URL. `www.legislation.vic.gov.au` allows the version pages;
`content.legislation.vic.gov.au`, which serves the files themselves, disallows everything,
so downloading needs `allow_disallowed=True` — a deliberate choice the caller records, never
this module's default.

Offline by default in the sense that matters: a file already on disk is never re-fetched.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib import robotparser
from urllib.parse import urljoin, urlsplit

import httpx
import yaml
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

SITE = "https://www.legislation.vic.gov.au"
USER_AGENT = "LatchLegalCorpus/0.1 (Monash FIT3195 student project; honours robots.txt)"
CRAWL_DELAY = 2.0  # seconds; www's robots.txt asks for 2
TIMEOUT = 180.0

Kind = Literal["act", "regulation", "gazette", "guidance", "secondary", "austlii"]
Tier = Literal[1, 2, 3]

# A version number as the site prints it: three digits, optionally one letter ("079A").
VERSION_RE = re.compile(r"^\d{3}[A-Z]?$")
# "…ac.054.DOCX" — an information notice, not the instrument.
NOTICE_RE = re.compile(r"ac\.\d+[a-z]?\.(docx|pdf)$", re.IGNORECASE)
DOC_HREF_RE = re.compile(r"\.(docx|pdf)$", re.IGNORECASE)


@dataclass(frozen=True)
class Source:
    """One instrument from sources.yaml."""

    instrument_id: str
    kind: Kind
    tier: Tier
    title: str
    index_url: str
    notes: str = ""
    # Regulations only. `principal_act` is what "section 31 of the Act" means inside this
    # instrument; `revoked_by` is the instrument whose commencement ended this one. Both are
    # read by `rulegen.discover`, and both are verified against the instruments' own text
    # (`rulegen/verify/dates.py`) rather than trusted. Acquisition ignores them.
    principal_act: str | None = None
    revoked_by: str | None = None


@dataclass(frozen=True)
class VersionLink:
    """A row of an instrument's version history, before anything is downloaded."""

    version: str  # "098", "079A" — exactly as the site prints it
    effective_from: date | None  # None only for as-made instruments
    status: str  # "In force" | "Superseded" | "as made"
    page_url: str
    docx_url: str | None  # the INSTRUMENT's docx, never an information notice
    pdf_url: str | None

    @property
    def best_url(self) -> str | None:
        """The document to download: DOCX if the site has one, else the authorised PDF."""
        return self.docx_url or self.pdf_url

    @property
    def suffix(self) -> str:
        return "docx" if self.docx_url else "pdf"


@dataclass(frozen=True)
class FetchedVersion:
    """A version whose file is on disk."""

    instrument_id: str
    kind: Kind
    version: str
    effective_from: date | None
    source_url: str  # the version page, which is citable
    document_url: str  # the file actually downloaded
    filename: str  # "rta1997vic/v098.docx", relative to the raw dir
    sha256: str
    bytes: int
    downloaded: bool  # False = already on disk, left alone


class RobotsDisallowed(Exception):
    """The site's robots.txt forbids fetching this URL."""


def load_sources(path: Path) -> list[Source]:
    """Read sources.yaml. Order is preserved, so acquisition is deterministic."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Source(**entry) for entry in raw["sources"]]


def parse_date(text: str) -> date | None:
    """'29 Mar 2021' or '1 July 1998' -> date. None if the column is empty."""
    text = text.strip()
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            # A commencement date has no time or zone, so .date() is the whole point.
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007 — see above
        except ValueError:
            continue
    return None


def parse_version_list(html: str, base_url: str) -> list[tuple[str, date | None, str, str]]:
    """Version history rows as (version, effective_from, status, page_url).

    Empty for an as-made instrument, whose page has no version history at all.
    """
    soup = BeautifulSoup(html, "lxml")
    rows: list[tuple[str, date | None, str, str]] = []
    for li in soup.select("li.lgs-version-history__version-list-item"):
        anchor = li.find("a", href=True)
        version_el = li.select_one(".lgs-version-history__columns-version")
        if anchor is None or version_el is None:
            continue
        version = version_el.get_text(strip=True)
        if not VERSION_RE.match(version):
            log.warning("skipping unrecognised version label %r", version)
            continue
        date_el = li.select_one(".lgs-version-history__columns-date")
        status_el = li.select_one(".lgs-version-history__columns-status")
        rows.append(
            (
                version,
                parse_date(date_el.get_text(strip=True)) if date_el else None,
                status_el.get_text(strip=True) if status_el else "",
                urljoin(base_url, str(anchor["href"])),
            )
        )
    rows.sort(key=version_sort_key)
    return rows


def pick_documents(html: str, base_url: str) -> tuple[str | None, str | None]:
    """(docx_url, pdf_url) for the instrument itself, skipping information notices.

    Older pages list `…ac.NNN.DOCX` — an "Information Notice" recording what changed —
    *before* the instrument. Taking the first .docx link gets an 11 KB notice instead of
    the Act, which is why NOTICE_RE exists.
    """
    soup = BeautifulSoup(html, "lxml")
    docx: str | None = None
    pdf: str | None = None
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        path = urlsplit(href).path
        if not DOC_HREF_RE.search(path) or NOTICE_RE.search(path):
            continue
        absolute = urljoin(base_url, href)
        if path.lower().endswith(".docx") and docx is None:
            docx = absolute
        elif path.lower().endswith(".pdf") and pdf is None:
            pdf = absolute
    return docx, pdf


def version_sort_key(row: tuple[str, object, object, object] | VersionLink) -> tuple[int, str]:
    """Sort by the numeric part, then the letter: 079 < 079A < 080."""
    version = row.version if isinstance(row, VersionLink) else row[0]
    match = re.match(r"\d+", version)
    return (int(match.group()) if match else 0, version)


class Fetcher:
    """An HTTP client that honours robots.txt and the crawl delay, and caches nothing.

    `allow_disallowed=True` downloads from a host whose robots.txt forbids it. That is a
    decision for the team, recorded in docs/DECISIONS.md — never a default here.
    """

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        allow_disallowed: bool = False,
        delay: float = CRAWL_DELAY,
    ) -> None:
        self._client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, follow_redirects=True
        )
        self._allow_disallowed = allow_disallowed
        self._delay = delay
        self._robots: dict[str, robotparser.RobotFileParser] = {}
        self._last = 0.0

    def _rules(self, url: str) -> robotparser.RobotFileParser:
        origin = "{}://{}".format(*urlsplit(url)[:2])
        if origin not in self._robots:
            parser = robotparser.RobotFileParser()
            parser.set_url(origin + "/robots.txt")
            try:
                parser.read()
            except OSError:  # no robots.txt reachable: assume nothing is forbidden
                parser.parse([])
            self._robots[origin] = parser
        return self._robots[origin]

    def allowed(self, url: str) -> bool:
        return self._rules(url).can_fetch(USER_AGENT, url)

    def _wait(self) -> None:
        pause = self._delay - (time.monotonic() - self._last)
        if pause > 0:
            time.sleep(pause)
        self._last = time.monotonic()

    def get(self, url: str) -> httpx.Response:
        """One throttled GET. Raises RobotsDisallowed unless the caller opted in."""
        if not self.allowed(url) and not self._allow_disallowed:
            raise RobotsDisallowed(url)
        self._wait()
        response = self._client.get(url)
        response.raise_for_status()
        return response

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Fetcher:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def discover(source: Source, fetcher: Fetcher) -> list[VersionLink]:
    """Every version of `source`, with the document links read off each version page.

    One request for the index plus one per version, all throttled. An as-made instrument
    has no version history, so its index page *is* its single version.
    """
    index_html = fetcher.get(source.index_url).text
    rows = parse_version_list(index_html, source.index_url)
    if not rows:
        docx, pdf = pick_documents(index_html, source.index_url)
        log.info(
            "%s: no version history; treating as a single as-made version",
            source.instrument_id,
        )
        return [VersionLink("001", None, "as made", source.index_url, docx, pdf)]

    links: list[VersionLink] = []
    for version, effective_from, status, page_url in rows:
        docx, pdf = pick_documents(fetcher.get(page_url).text, page_url)
        if docx is None and pdf is None:
            log.warning("%s v%s: no document on %s", source.instrument_id, version, page_url)
        links.append(VersionLink(version, effective_from, status, page_url, docx, pdf))
    log.info("%s: %d versions discovered", source.instrument_id, len(links))
    return links


def acquire(
    source: Source,
    links: Sequence[VersionLink],
    out: Path,
    fetcher: Fetcher,
) -> Iterator[FetchedVersion]:
    """Download each version into `out/<instrument_id>/vNNN.<ext>`, skipping what's there.

    `out` is the raw directory (`data/legal/raw`), which is gitignored. A file already on
    disk is hashed and reported, never re-fetched, so this is safe to re-run and safe to
    interrupt.
    """
    for link in links:
        if link.best_url is None:
            continue
        relative = f"{source.instrument_id}/v{link.version}.{link.suffix}"
        destination = out / relative
        if destination.is_file() and destination.stat().st_size > 0:
            body = destination.read_bytes()
            downloaded = False
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            body = fetcher.get(link.best_url).content
            destination.write_bytes(body)
            downloaded = True
            log.info("fetched %s (%d bytes)", relative, len(body))
        yield FetchedVersion(
            instrument_id=source.instrument_id,
            kind=source.kind,
            version=link.version,
            effective_from=link.effective_from,
            source_url=link.page_url,
            document_url=link.best_url,
            filename=relative,
            sha256=hashlib.sha256(body).hexdigest(),
            bytes=len(body),
            downloaded=downloaded,
        )


SOURCES_CSV_COLUMNS = (
    "instrument_id",
    "kind",
    "version_no",
    "effective_from",
    "source_url",
    "filename",
    "notes",
)


def write_sources_csv(fetched: Sequence[FetchedVersion], path: Path) -> None:
    """Write latch/legal/data/sources.csv — committed, one row per file.

    Sorted by instrument then version so the file is stable across runs and a re-run with
    no new versions produces no diff.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(fetched, key=lambda f: (f.instrument_id, version_sort_key_str(f.version)))
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(SOURCES_CSV_COLUMNS)
        for f in rows:
            writer.writerow(
                [
                    f.instrument_id,
                    f.kind,
                    f.version,
                    f.effective_from.isoformat() if f.effective_from else "",
                    f.source_url,
                    f.filename,
                    f"sha256={f.sha256}",
                ]
            )


def version_sort_key_str(version: str) -> tuple[int, str]:
    match = re.match(r"\d+", version)
    return (int(match.group()) if match else 0, version)


__all__ = [
    "CRAWL_DELAY",
    "SITE",
    "USER_AGENT",
    "FetchedVersion",
    "Fetcher",
    "RobotsDisallowed",
    "Source",
    "VersionLink",
    "acquire",
    "discover",
    "load_sources",
    "parse_date",
    "parse_version_list",
    "pick_documents",
    "write_sources_csv",
]
