"""V7 — a second copy of the text: our parsed section == AustLII's copy of it.

§4: "legislation.vic.gov.au text == AustLII text for each quoted section (current version, and
historical where AustLII has it). Catches our DOCX parser dropping or merging text. Build fails."

## Where the second copy comes from

AustLII sits behind a Cloudflare bot challenge: on 2026-10-03 even its robots.txt answered
HTTP 403 to an honest, identified client. Automated fetching is therefore **not attempted** —
getting around a bot challenge would be the wrong way to build a legal-text check. Instead a
person opens the section on AustLII, copies its text, and saves it to

    rulegen/sources/austlii/<act_id>/s<section_id>.v<version_label>.txt

(first line: the AustLII URL it was copied from). The check compares that copy with the text
the pipeline parsed from the authorised DOCX. No copy → `inconclusive`, with the path to save.

## The comparison

Both texts go through `latch.legal.normalise` plus a whitespace collapse. AustLII wraps a
section in navigation and amendment notes, so the test is that **every line of our body appears
in the copy, in order**: missing or merged text on our side fails it, extra AustLII material
between or around the lines does not.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final

from latch.legal.normalise import normalise
from rulegen.corpus import Corpus
from rulegen.schema import Quote, RuleExtraction
from rulegen.verify import CheckResult

ROOT: Final = Path(__file__).resolve().parents[2]
AUSTLII_DIR: Final = ROOT / "rulegen" / "sources" / "austlii"
NAME = "our parsed text matches AustLII's copy"

_SPACE: Final = re.compile(r"\s+")
_STARS: Final = re.compile(r"^[\s*]*$")
_W: Final = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Paragraph styles that open the next provision (or a Part/Division), so end a section's text.
_SECTION_HEADING_STYLE: Final = "DraftHeading1"
_CONTEXT_HEADING_PREFIX: Final = "Heading-"


# ---- the second copy when there is no AustLII copy (D21) --------------------------------
#
# AustLII cannot be fetched by a program (bot challenge), and a person may not have saved a
# copy yet. What V7 is FOR is catching our DOCX parser (python-docx + the style rules in
# latch.legal.extract_sections) dropping or merging text. A second, independent reading of the
# same authorised file catches exactly that: the raw WordprocessingML is read with zipfile +
# lxml, every paragraph and table row in document order, with no python-docx and no style
# filtering, and our parsed body must appear in it line by line, in order. It cannot catch an
# error in the authorised file itself — but legislation.vic.gov.au's authorised version is the
# law, and AustLII's copy is derived from it. The result says which copy was used, and a
# saved AustLII copy always takes precedence.


def docx_paragraphs(path: Path) -> list[tuple[str, str]]:
    """(style id, text) for every body paragraph and table row of a DOCX, in document order.

    Tabs and breaks become spaces; a table row is its cells joined with " | ".
    """
    # legal dependency group, imported only when used; lxml ships no type information
    from lxml import etree  # type: ignore[import-untyped]  # noqa: PLC0415

    with zipfile.ZipFile(path) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body = root.find(f"{_W}body")
    out: list[tuple[str, str]] = []
    for child in body if body is not None else ():
        if child.tag == f"{_W}p":
            style = child.find(f"{_W}pPr/{_W}pStyle")
            out.append((style.get(f"{_W}val", "") if style is not None else "", _text(child)))
        elif child.tag == f"{_W}tbl":
            for row in child.iter(f"{_W}tr"):
                cells = [
                    " ".join(" ".join(_text(p) for p in cell.iter(f"{_W}p")).split())
                    for cell in row.findall(f"{_W}tc")
                ]
                out.append(("<table>", " | ".join(c for c in cells if c)))
    return out


def _text(paragraph: object) -> str:
    parts: list[str] = []
    for element in paragraph.iter():  # type: ignore[attr-defined]  # an lxml element
        if element.tag == f"{_W}t":
            parts.append(element.text or "")
        elif element.tag in (f"{_W}tab", f"{_W}br", f"{_W}cr"):
            parts.append(" ")
    return "".join(parts)


def section_regions(
    paragraphs: Sequence[tuple[str, str]], section_id: str, heading: str
) -> Iterator[list[str]]:
    """The text after each paragraph reading "<section id> <heading>", up to the next section
    (or Part/Division) heading. Table-of-contents entries are skipped."""
    target = _flat(f"{section_id} {heading}")
    for i, (style, text) in enumerate(paragraphs):
        if style.startswith("TOC") or _flat(text) != target:
            continue
        j = i + 1
        while j < len(paragraphs) and not (
            paragraphs[j][0] == _SECTION_HEADING_STYLE
            or paragraphs[j][0].startswith(_CONTEXT_HEADING_PREFIX)
        ):
            j += 1
        yield [t for _, t in paragraphs[i + 1 : j]]


def compare_independent(ours: str, region: Sequence[str]) -> bool:
    """`compare` against one region of the raw document, ignoring "* * *" elision lines (they
    mark repealed text, which our parser writes as "*****")."""
    body = "\n".join(ln for ln in ours.splitlines() if not _STARS.match(ln))
    return compare(body, "\n".join(region))


def copy_path(act_id: str, section_id: str, version_label: str, root: Path = AUSTLII_DIR) -> Path:
    return root / act_id / f"s{section_id}.v{version_label}.txt"


def _shown(path: Path) -> str:
    """The path relative to the repo when it is inside it (it always is outside tests)."""
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.as_posix()


def _flat(text: str) -> str:
    return _SPACE.sub(" ", normalise(text)).strip()


def compare(ours: str, theirs: str) -> bool:
    """True when every line of our body (one per subsection) appears in their copy, in order.

    Line by line rather than as one block, because AustLII interleaves amendment notes between
    subsections; a dropped or merged subsection on our side still fails it.
    """
    flat = _flat(theirs)
    pos = 0
    for line in (ln for ln in ours.splitlines() if ln.strip()):
        at = flat.find(_flat(line), pos)
        if at < 0:
            return False
        pos = at + len(_flat(line))
    return True


def check(
    extraction: RuleExtraction, corpus: Corpus, *, root: Path = AUSTLII_DIR
) -> list[CheckResult]:
    """One V7 result per value with a quote."""
    out: list[CheckResult] = []
    for param in extraction.params:
        q = param.quote
        if param.value is None or q is None:
            out.append(CheckResult("V7", NAME, "not_applicable", "no value claimed", param.name))
            continue
        path = copy_path(q.act_id, q.section_id, q.version_label, root)
        section = corpus.sections(q.act_id, q.version_label).get(q.section_id)
        if section is None:
            out.append(
                CheckResult("V7", NAME, "failed", f"{q.label} is not in the corpus", param.name)
            )
            continue
        if not path.is_file():
            out.append(
                _independent(
                    corpus,
                    q,
                    heading=section.heading,
                    body=section.body,
                    param=param.name,
                    austlii_path=path,
                )
            )
            continue
        theirs = path.read_text(encoding="utf-8").split("\n", 1)[-1]
        if compare(section.body, theirs):
            out.append(
                CheckResult(
                    "V7", NAME, "passed", f"{q.label} body found in AustLII copy", param.name
                )
            )
        else:
            out.append(
                CheckResult(
                    "V7",
                    NAME,
                    "failed",
                    f"{q.label}: our parsed body is not in the AustLII copy — the DOCX parser "
                    "may have dropped or merged text",
                    param.name,
                )
            )
    return out


def _independent(
    corpus: Corpus, q: Quote, *, heading: str, body: str, param: str, austlii_path: Path
) -> CheckResult:
    """V7 against an independent parse of the authorised DOCX (see the note above)."""
    label = q.label
    source = corpus.source_path(q.act_id, q.version_label)
    hint = f"a saved AustLII copy at {_shown(austlii_path)} would take precedence"
    if source is None or source.suffix.lower() != ".docx":
        return CheckResult(
            "V7",
            NAME,
            "inconclusive",
            f"no AustLII copy and no authorised DOCX on disk for {label}; {hint}",
            param,
        )
    regions = list(section_regions(docx_paragraphs(source), q.section_id, heading))
    if not regions:
        return CheckResult(
            "V7",
            NAME,
            "inconclusive",
            f"{label}: the heading was not found in an independent read of the authorised "
            f"DOCX; {hint}",
            param,
        )
    if any(compare_independent(body, region) for region in regions):
        return CheckResult(
            "V7",
            NAME,
            "passed",
            f"{label} body found in an independent raw-XML read of the authorised DOCX "
            f"({source.name}; no AustLII copy)",
            param,
        )
    return CheckResult(
        "V7",
        NAME,
        "failed",
        f"{label}: our parsed body is not in an independent raw-XML read of the authorised "
        "DOCX — the DOCX parser may have dropped or merged text",
        param,
    )


__all__ = [
    "AUSTLII_DIR",
    "NAME",
    "check",
    "compare",
    "compare_independent",
    "copy_path",
    "docx_paragraphs",
    "section_regions",
]
