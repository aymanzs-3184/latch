"""Stage 5, route C — official guidance pages, read for the **current** interval only.

Spec: `docs/plans/rule_authoring.md` §1 Tier 3, §3 stage 5 route C, §4 V6. Tier 3 is a
cross-check, never a value source: nothing read here can reach the pack. It feeds V6 (route A's
current value == what the guidance says) and, with route B, `out/independent_params.yaml`.

Two halves:

1. **Snapshots** (`snapshot`) — a dated copy of each page, with its sha256 and fetch time, under
   `rulegen/sources/secondary/<id>/<YYYY-MM-DD>.html`. Committed, so V6 re-runs offline and a
   reader can see exactly what the guidance said on the day it was checked. The fetcher honours
   robots.txt **including** `Crawl-delay` and `Visit-time` (CAV asks for 03:00-08:45 UTC only),
   and a site that refuses automated access is simply not snapshotted.
2. **Reading** (`read_current`) — route B's model (LangExtract) over the page text with its own
   prompt, `prompts/secondary_v1.md`. Same schema, same grounding rules as route B.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Final

import httpx
import yaml
from bs4 import BeautifulSoup

from rulegen.acquire import USER_AGENT, Fetcher, RobotsDisallowed
from rulegen.corpus import Section
from rulegen.discover import RuleTargetSpec
from rulegen.extract_b import DESCRIPTIONS_B, ClientB, RequestB, RouteBError, RouteBReading

log = logging.getLogger(__name__)

ROOT: Final = Path(__file__).resolve().parent.parent
SECONDARY_YAML: Final = ROOT / "rulegen" / "secondary.yaml"
SNAPSHOT_DIR: Final = ROOT / "rulegen" / "sources" / "secondary"
PROMPT_PATH_C: Final = ROOT / "rulegen" / "prompts" / "secondary_v1.md"
# A guidance page is long; the reading sees at most this much of its main text.
MAX_PAGE_CHARS: Final = 20000
MIN_DELAY_S: Final = 5.0

_VISIT_TIME: Final = re.compile(r"^\s*visit-time\s*:\s*(\d{4})\s*-\s*(\d{4})", re.I | re.M)
_CRAWL_DELAY: Final = re.compile(r"^\s*crawl-delay\s*:\s*([\d.]+)", re.I | re.M)


@dataclass(frozen=True, slots=True)
class SecondarySource:
    id: str
    publisher: str
    url: str | None
    rules: tuple[str, ...]


def load_secondary(path: Path = SECONDARY_YAML) -> list[SecondarySource]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        SecondarySource(
            id=s["id"], publisher=s["publisher"], url=s.get("url"), rules=tuple(s["rules"])
        )
        for s in raw["sources"]
    ]


# ---- robots: the parts urllib.robotparser ignores -----------------------------------------


@dataclass(frozen=True, slots=True)
class Politeness:
    window: tuple[time, time] | None  # Visit-time, UTC
    delay_s: float


def politeness(robots_txt: str) -> Politeness:
    """Visit-time and Crawl-delay from a robots.txt (a BOM and tabs are tolerated)."""
    text = robots_txt.lstrip("﻿")
    window = None
    if m := _VISIT_TIME.search(text):
        a, b = m.group(1), m.group(2)
        window = (time(int(a[:2]), int(a[2:])), time(int(b[:2]), int(b[2:])))
    delay = MIN_DELAY_S
    if m := _CRAWL_DELAY.search(text):
        delay = max(delay, float(m.group(1)))
    return Politeness(window=window, delay_s=delay)


def in_window(now: datetime, window: tuple[time, time] | None) -> bool:
    """True when `now` (aware) falls inside the site's Visit-time window, or there is none."""
    if window is None:
        return True
    t = now.astimezone(UTC).time()
    start, end = window
    return start <= t <= end if start <= end else (t >= start or t <= end)


# ---- snapshots ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Snapshot:
    source_id: str
    url: str
    fetched_at: str  # ISO UTC
    sha256: str
    html_path: Path

    @property
    def day(self) -> str:
        return self.fetched_at[:10]


def snapshot(
    source: SecondarySource,
    *,
    now: datetime,
    out_dir: Path = SNAPSHOT_DIR,
    client: httpx.Client | None = None,
) -> Snapshot | str:
    """Fetch one page politely. Returns the snapshot, or a sentence saying why not."""
    if source.url is None:
        return f"{source.id}: no URL recorded yet (secondary.yaml)"
    http = client or httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True
    )
    origin = _origin(source.url)
    try:
        robots = http.get(origin + "/robots.txt")
        rules = politeness(robots.text if robots.status_code == httpx.codes.OK else "")
    except httpx.HTTPError as e:
        return f"{source.id}: robots.txt unreachable ({type(e).__name__}); not fetching"
    if not in_window(now, rules.window):
        start, end = rules.window or (time(), time())
        return (
            f"{source.id}: outside the site's Visit-time {start:%H%M}-{end:%H%M} UTC; "
            "run `python -m rulegen snapshot` inside it"
        )
    fetcher = Fetcher(http, delay=rules.delay_s)
    try:
        response = fetcher.get(source.url)
    except RobotsDisallowed:
        return f"{source.id}: robots.txt disallows {source.url}"
    except httpx.HTTPError as e:
        return f"{source.id}: fetch failed ({type(e).__name__})"
    body = response.content
    sha = hashlib.sha256(body).hexdigest()
    day = now.astimezone(UTC).date().isoformat()
    target = out_dir / source.id
    target.mkdir(parents=True, exist_ok=True)
    html_path = target / f"{day}.html"
    html_path.write_bytes(body)
    meta = {
        "source_id": source.id,
        "url": str(response.url),
        "fetched_at": now.astimezone(UTC).isoformat(timespec="seconds"),
        "sha256": sha,
    }
    (target / f"{day}.json").write_text(
        json.dumps(meta, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return Snapshot(source.id, meta["url"], meta["fetched_at"], sha, html_path)


def _origin(url: str) -> str:
    parsed = httpx.URL(url)
    return f"{parsed.scheme}://{parsed.host}"


def latest(source_id: str, out_dir: Path = SNAPSHOT_DIR) -> Snapshot | None:
    """The newest committed snapshot for a source whose bytes still match their sha."""
    metas = sorted((out_dir / source_id).glob("*.json"))
    for meta_path in reversed(metas):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        html_path = meta_path.with_suffix(".html")
        if (
            html_path.is_file()
            and hashlib.sha256(html_path.read_bytes()).hexdigest() == meta["sha256"]
        ):
            return Snapshot(source_id, meta["url"], meta["fetched_at"], meta["sha256"], html_path)
        log.warning("%s: snapshot %s does not match its sha; skipped", source_id, html_path.name)
    return None


def page_text(html: bytes | str) -> str:
    """The page's readable text: scripts, styles and navigation dropped, one line per block."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form"]):
        tag.decompose()
    main = soup.find("main") or soup.body or soup
    lines = (" ".join(chunk.split()) for chunk in main.get_text("\n").splitlines())
    return "\n".join(line for line in lines if line)[:MAX_PAGE_CHARS]


# ---- reading -----------------------------------------------------------------------------


def request_for(spec: RuleTargetSpec, source: SecondarySource, snap: Snapshot) -> RequestB:
    """A route B request whose one "section" is the guidance page as snapshotted."""
    text = page_text(snap.html_path.read_bytes())
    page = Section(
        act_id=source.id,
        version_label=snap.day,
        section_id="page",
        heading=source.publisher,
        body=text,
    )
    return RequestB(
        rule_id=spec.rule_id,
        interval_id=f"{spec.rule_id}@current",
        description=DESCRIPTIONS_B[spec.rule_id],
        # A guidance page is about the current law: params tied to a provision (`only_with`)
        # are read only from that provision's own intervals, never from a page.
        params=tuple((p.name, p.unit) for p in spec.params_for(())),
        sections=(page,),
        prompt_path=PROMPT_PATH_C,
    )


@dataclass(frozen=True, slots=True)
class SecondaryReading:
    source_id: str
    snapshot_day: str | None
    reading: RouteBReading | None
    reason: str  # why there is no reading, or "" when there is one


def read_current(
    spec: RuleTargetSpec,
    sources: Sequence[SecondarySource],
    client: ClientB,
    *,
    snapshot_dir: Path = SNAPSHOT_DIR,
) -> list[SecondaryReading]:
    """Route C for one rule: every guidance source named for it, with a reason for each gap."""
    out: list[SecondaryReading] = []
    wanted = set(spec.secondary)
    for source in sources:
        if source.id not in wanted:
            continue
        snap = latest(source.id, snapshot_dir)
        if snap is None:
            reason = "no URL recorded" if source.url is None else "no snapshot taken yet"
            out.append(SecondaryReading(source.id, None, None, reason))
            continue
        try:
            reading = client.read(request_for(spec, source, snap))
        except RouteBError as e:
            out.append(SecondaryReading(source.id, snap.day, None, f"no reading: {e}"))
            continue
        out.append(SecondaryReading(source.id, snap.day, reading, ""))
    return out


__all__ = [
    "PROMPT_PATH_C",
    "Politeness",
    "SecondaryReading",
    "SecondarySource",
    "Snapshot",
    "in_window",
    "latest",
    "load_secondary",
    "page_text",
    "politeness",
    "read_current",
    "request_for",
    "snapshot",
]
