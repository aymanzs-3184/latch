"""The real prescribed lease forms as docxtpl templates (IMPLEMENTATION_PHASES P4.3; K1/K5).

`builtin` rendering (`render.py`) is our own summary of the forms in Courier. This module
renders the same leases on the **prescribed forms themselves**, taken from the authorised
DOCX of the Regulations that prescribe them (`data/legal/raw`, the legal corpus):

- `form1-2021`: Form 1, residential rental agreement of no more than 5 years, RTR 2021 v001,
  for agreements made from 2021-03-29;
- `form1-2025`: the same form as amended, RTR 2021 v005 (2025-11-25), from 2025-11-25;
- `pre2021`: Form 1, residential tenancy agreement, RTR 2019 v002, before 2021-03-29.

`build_templates()` cuts Form 1 out of each Regulations DOCX and turns every `[insert ...]`
slot and every tick-box into a docxtpl placeholder, writing `corpus/templates/*.docx` (committed;
the edits are listed in `corpus/templates/TEMPLATES.md`). `fill()` renders one lease into a DOCX;
LibreOffice turns it into a PDF (`convert`, in `Dockerfile.corpus` when `soffice` is not on PATH);
`normalise_pdf` pins the PDF's dates and ids so the bytes are reproducible; `read_layout` reads
the PDF's text layer back (`pages.json`) and finds each printed truth value's box.

Only what the six lease fields, the parties and the additional terms need is filled; everything
else a form asks for gets a plausible fixed value. The 2019 form is used for every pre-2021 lease,
including those made before it commenced (2019-06-19; the 2008 form applied before): the fields
Latch reads are the same on both, which is what the corpus measures.
"""

from __future__ import annotations

import copy
import hashlib
import io
import random
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import docx
import pdfplumber
from docx.oxml.ns import qn
from docxtpl import DocxTemplate  # type: ignore[import-untyped]  # ships no type information
from lxml import etree  # type: ignore[import-untyped]  # no stubs installed

from corpus.inject import Parties
from corpus.render import print_date, print_money
from corpus.sample import CaseSpec
from corpus.schema import ManifestClause
from latch.contracts import BBox, Era, FieldName, PageText, Word

ROOT: Final = Path(__file__).resolve().parent.parent
RAW: Final = ROOT / "data" / "legal" / "raw"
TEMPLATE_DIR: Final = ROOT / "corpus" / "templates"

TICKED: Final = "\u2612"  # ☒
EMPTY: Final = "\u2610"  # ☐
BOX_FONT: Final = "DejaVu Sans"  # has both glyphs; installed in Dockerfile.corpus
FIXED_PDF_DATE: Final = b"D:20250101000000Z"
LINE_TOL: Final = 0.006  # words whose tops differ by < 0.6% of the page share a line
SIDE_NOTE_STYLES: Final = frozenset({"SideNote", "ShoulderReference", "DraftSideNote"})
DOLLAR_RATE: Final = 0.5  # share of form leases whose amounts are written with a "$"


@dataclass(frozen=True)
class FormSource:
    """Where one template comes from, and how each of its slots is filled."""

    template: str
    act_id: str
    version: str
    # "[insert X]" -> a context key per occurrence, in document order. A slot whose text is
    # listed once fills every occurrence with that key.
    slots: Mapping[str, Sequence[str]]
    # Context key per tick-box, in document order (each Wingdings box glyph).
    boxes: Sequence[str]
    # Paragraphs whose whole text is this get a docxtpl paragraph condition (pre-2021's
    # "*weekly / *fortnightly / *monthly", where a party deletes what does not apply).
    conditional: Mapping[str, str] = None  # type: ignore[assignment]  # set in __post_init__

    def __post_init__(self) -> None:
        if self.conditional is None:
            object.__setattr__(self, "conditional", {})

    @property
    def path(self) -> Path:
        return TEMPLATE_DIR / f"{self.template}.docx"

    @property
    def source(self) -> Path:
        return RAW / self.act_id / f"v{self.version}.docx"


_FORM1_SLOTS: Final[Mapping[str, Sequence[str]]] = {
    "[insert date agreement is signed]": ["agreement_date"],
    "[insert address of premises]": ["premises"],
    "[insert name of rental provider]": ["provider_name"],
    "[insert address of rental provider if there is no agent acting for the rental provider]": [
        "provider_address"
    ],
    "[insert phone number of rental provider if there is no agent acting for the rental provider]": [  # noqa: E501
        "provider_phone"
    ],
    "[insert ACN if applicable]": ["na"],
    "[insert email address of rental provider if there is no agent acting for the rental provider]": [  # noqa: E501
        "provider_email"
    ],
    "[insert name of agent]": ["agent_name"],
    "[insert address of agent]": ["agent_address"],
    "[insert phone number of agent]": ["agent_phone"],
    "[insert ACN of agent if applicable]": ["na"],
    "[insert email address of agent]": ["agent_email"],
    "[insert name of each renter]": ["renter_names"],
    "[insert address of each renter]": ["renter_address"],
    "[insert phone number of each renter]": ["renter_phones"],
    "[insert email address of each renter]": ["renter_emails"],
    "[insert start date]": ["start_fixed", "start_periodic"],
    "[insert end date]": ["end_date"],
    "[insert rent amount]": ["rent_amount"],
    "[insert day]": ["rent_day"],
    "[insert date]": ["first_rent_date"],
    "[insert bond amount]": ["bond_amount"],
    "[insert date bond is due]": ["bond_due"],
    "[insert details]": ["na"],
    "[insert any applicable payment details]": ["payment_details"],
    "[insert email address, mobile phone number or other electronic contact details]": ["na"],
    "[insert email address, mobile phone number or other electronic contact details for each renter who consents]": [  # noqa: E501
        "none"
    ],
    "[insert name of emergency contact]": ["emergency_name"],
    "[insert phone number of emergency contact]": ["emergency_phone"],
    "[insert email address of emergency contact]": ["emergency_email"],
    "[insert additional terms]": ["@additional_terms"],
    "[insert signature of rental provider]": ["provider_signature"],
    "[insert signature of renter]": ["renter_signature"],
    "[insert date of signing]": ["agreement_date"],
}
_FORM1_BOXES: Final = (
    "box_fixed", "box_periodic", "box_week", "box_fortnight", "box_month",
    "box_debit", "box_deposit", "box_cash", "box_cheque", "box_money_order", "box_bpay",
    "box_other", "box_provider_eservice_yes", "box_provider_eservice_no",
    "box_renter_eservice_yes", "box_renter_eservice_no", "box_oc_yes", "box_oc_no",
    "box_report_provided", "box_report_will_be",
)  # fmt: skip

_PRE2021_SLOTS: Final[Mapping[str, Sequence[str]]] = {
    "[insert date]": ["agreement_date", "bond_due", "start_fixed", "end_date", "start_periodic"],
    "[insert place of agreement]": ["place"],
    "[insert name, ACN (if LANDLORD is a company) and address of landlord]": ["provider_block"],
    "[insert name, ACN (if agent is a company), business address and telephone number of agent]": [
        "agent_block"
    ],
    "[insert name, ACN (if TENANT is a company) and address of tenant]": ["renter_block"],
    "[insert premises address]": ["premises"],
    "[insert rent amount]": ["rent_amount"],
    "[insert date first rent payment due]": ["first_rent_date"],
    "[insert the date of each month when the rent is due]": ["rent_day_monthly"],
    "[insert place rent is paid]": ["payment_details"],
    "[insert bond amount]": ["bond_amount"],
    "[insert period]": ["period_text"],
    "[insert email address]": ["renter_eservice", "provider_eservice"],
    "[insert signature of LANDLORD]": ["provider_signature"],
    "[insert signature of TENANT]": ["renter_signature"],
}
_PRE2021_BOXES: Final = (
    "box_renter_eservice_yes", "box_renter_eservice_no",
    "box_provider_eservice_yes", "box_provider_eservice_no",
)  # fmt: skip
_PRE2021_CONDITIONAL: Final = {
    "*weekly": "period_week",
    "*fortnightly": "period_fortnight",
    "*monthly": "period_month",
}

SOURCES: Final[dict[str, FormSource]] = {
    "form1-2021": FormSource("form1-2021", "rtr2021vic", "001", _FORM1_SLOTS, _FORM1_BOXES),
    "form1-2025": FormSource("form1-2025", "rtr2021vic", "005", _FORM1_SLOTS, _FORM1_BOXES),
    "pre2021": FormSource(
        "pre2021", "rtr2019vic", "002", _PRE2021_SLOTS, _PRE2021_BOXES, _PRE2021_CONDITIONAL
    ),
}
ERA_TEMPLATE: Final = {
    Era.PRE_2021: "pre2021",
    Era.FROM_2021: "form1-2021",
    Era.FROM_2025: "form1-2025",
}


class FormError(Exception):
    """A template could not be built or rendered."""


# ---- building the templates -------------------------------------------------------------


def _text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(qn("w:t")))


def _form_range(body: etree._Element) -> tuple[int, int]:
    kids = list(body)
    starts = [i for i, k in enumerate(kids) if _text(k).strip() == "Form 1"]
    ends = [i for i, k in enumerate(kids) if _text(k).strip() == "Form 2"]
    if not starts or not ends:
        raise FormError("Form 1 / Form 2 headings not found")
    return starts[0], ends[0]


def _runs_text(p: etree._Element) -> list[tuple[etree._Element, str]]:
    return [(t, t.text or "") for t in p.iter(qn("w:t"))]


def _replace_in_paragraph(p: etree._Element, old: str, new: str) -> bool:
    """Replace the first `old` in a paragraph whose text may be split across runs."""
    pieces = _runs_text(p)
    full = "".join(s for _t, s in pieces)
    at = full.find(old)
    if at < 0:
        return False
    end = at + len(old)
    pos = 0
    placed = False
    for t, s in pieces:
        start_here, end_here = pos, pos + len(s)
        pos = end_here
        if end_here <= at or start_here >= end:
            continue
        keep_head = s[: max(0, at - start_here)]
        keep_tail = s[max(0, end - start_here) :] if end <= end_here else ""
        t.text = keep_head + (new if not placed else "") + keep_tail
        placed = True
        if keep_head.endswith(" ") or keep_tail.startswith(" ") or " " in (t.text or ""):
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return True


def _paragraphs(el: etree._Element) -> list[etree._Element]:
    return [el] if el.tag == qn("w:p") else list(el.iter(qn("w:p")))


def build_template(src: FormSource) -> dict[str, int]:  # noqa: PLR0912 — one branch per slot kind
    """Cut Form 1 out of `src.source` and write `src.path`; returns what was replaced."""
    if not src.source.is_file():
        raise FormError(f"{src.source} is missing: run `python -m rulegen acquire`")
    document = docx.Document(str(src.source))
    body = document.element.body
    start, end = _form_range(body)
    kids = list(body)
    for k in kids[:start] + kids[end:]:
        if k.tag != qn("w:sectPr"):
            body.remove(k)
    # Side notes carry the instrument's amendment history ("Sch. 1 Form 2 amended by S.R. No.
    # 123/2025 reg. 11."), not form text; `latch.legal` drops them for the same reason.
    for p in list(body.iter(qn("w:p"))):
        style = p.find(f"{qn('w:pPr')}/{qn('w:pStyle')}")
        if style is not None and style.get(qn("w:val")) in SIDE_NOTE_STYLES:
            p.getparent().remove(p)
    # The Regulations' running headers and footers ("Schedule 4-Rental minimum standards",
    # "S.R. No. 3/2021") are the instrument's, not the form's: a filled-in form has none.
    for sect in body.iter(qn("w:sectPr")):
        for ref in [*sect.iter(qn("w:headerReference")), *sect.iter(qn("w:footerReference"))]:
            ref.getparent().remove(ref)

    counts: dict[str, int] = {}
    seen: dict[str, int] = {}
    boxes = 0
    for el in list(body):
        for p in _paragraphs(el):
            whole = _text(p).strip()
            cond = next(
                (v for k, v in src.conditional.items() if whole == k or whole.startswith(k + " ")),
                None,
            )
            if cond is not None:
                _wrap_conditional(p, cond)
                counts[cond] = counts.get(cond, 0) + 1
            # Tick-boxes: a Wingdings glyph (w:sym) becomes a text placeholder.
            for sym in list(p.iter(qn("w:sym"))):
                if boxes >= len(src.boxes):
                    raise FormError(f"{src.template}: more boxes than names")
                _sym_to_text(sym, "{{ " + src.boxes[boxes] + " }}")
                boxes += 1
            for slot, keys in src.slots.items():
                while slot in _text(p):
                    n = seen.get(slot, 0)
                    key = keys[min(n, len(keys) - 1)]
                    seen[slot] = n + 1
                    if key.startswith("@"):
                        _loop_paragraph(p, slot, key[1:])
                        break
                    _replace_in_paragraph(p, slot, "{{ " + key + " }}")
                    counts[key] = counts.get(key, 0) + 1
    leftover = sorted({m for el in body for m in re.findall(r"\[insert[^\]]*\]", _text(el))})
    if leftover:
        raise FormError(f"{src.template}: unmapped slots {leftover}")
    if boxes != len(src.boxes):
        raise FormError(f"{src.template}: {boxes} boxes, {len(src.boxes)} names")
    src.path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    document.save(buf)
    src.path.write_bytes(_stable_zip(buf.getvalue()))
    return {**counts, "boxes": boxes}


def _sym_to_text(sym: etree._Element, text: str) -> None:
    run = sym.getparent()
    t = etree.SubElement(run, qn("w:t"))
    t.text = text
    run.replace(sym, t)
    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        rpr = etree.Element(qn("w:rPr"))
        run.insert(0, rpr)
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = etree.SubElement(rpr, qn("w:rFonts"))
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(attr), BOX_FONT)


def _wrap_conditional(p: etree._Element, key: str) -> None:
    """`{%p if key %}` before the paragraph and `{%p endif %}` after it (docxtpl syntax)."""
    before, after = copy.deepcopy(p), copy.deepcopy(p)
    _set_only_text(before, "{%p if " + key + " %}")
    _set_only_text(after, "{%p endif %}")
    p.addprevious(before)
    p.addnext(after)
    # The "*" means "delete if inapplicable"; a filled-in form keeps only the chosen line.
    _replace_in_paragraph(p, "*", "")


def _loop_paragraph(p: etree._Element, slot: str, key: str) -> None:
    """One paragraph per item of `key`: `{%p for x in key %}` / `{{ x }}` / `{%p endfor %}`."""
    before, after = copy.deepcopy(p), copy.deepcopy(p)
    _set_only_text(before, "{%p for item in " + key + " %}")
    _set_only_text(after, "{%p endfor %}")
    _replace_in_paragraph(p, slot, "{{ item }}")
    p.addprevious(before)
    p.addnext(after)


def _set_only_text(p: etree._Element, text: str) -> None:
    ts = list(p.iter(qn("w:t")))
    if not ts:
        run = etree.SubElement(p, qn("w:r"))
        ts = [etree.SubElement(run, qn("w:t"))]
    ts[0].text = text
    for t in ts[1:]:
        t.text = ""


def _stable_zip(data: bytes) -> bytes:
    """Re-pack a DOCX with fixed timestamps and order, so a rebuilt template has one sha."""
    import zipfile  # noqa: PLC0415 — only the builder needs it

    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in sorted(src.namelist()):
            info = zipfile.ZipInfo(name, date_time=(2025, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            dst.writestr(info, src.read(name))
    return out.getvalue()


def build_templates() -> dict[str, dict[str, int]]:
    return {name: build_template(src) for name, src in SOURCES.items()}


def template_sha256(name: str) -> str:
    return hashlib.sha256(SOURCES[name].path.read_bytes()).hexdigest()


# ---- filling one lease --------------------------------------------------------------------


@dataclass(frozen=True)
class Filled:
    """One lease on its form: the DOCX, and the printed text of each truth value."""

    template: str
    docx: bytes
    printed: dict[FieldName, str]


def _style(rng: random.Random) -> tuple[str, Callable[[Any], str]]:
    style = rng.choice(("numeric", "long"))
    return style, lambda d: print_date(d, style)


def context(
    spec: CaseSpec, parties: Parties, clauses: Sequence[ManifestClause], rng: random.Random
) -> tuple[dict[str, Any], dict[FieldName, str]]:
    """The template context for one lease, and how each truth value is printed in it."""
    _style_name, d = _style(rng)
    # Many people write "$" after a "($)" label anyway; the 2019 form prints "$ " itself.
    with_dollar = spec.era is not Era.PRE_2021 and rng.random() < DOLLAR_RATE
    money: Callable[[Decimal], str] = print_money if with_dollar else (lambda m: f"{m:,.2f}")
    fixed = spec.end_date is not None
    provider, agent = parties.provider, parties.agent
    renters = parties.renters
    ctx: dict[str, Any] = {
        "na": "N/A",
        "agreement_date": d(spec.agreement_date),
        "premises": parties.premises,
        "place": parties.premises.split(",")[-1].strip()
        if "," in parties.premises
        else "Melbourne",
        "provider_name": provider.name,
        "provider_address": "C/- the agent" if agent else parties.premises,
        "provider_phone": provider.phone,
        "provider_email": provider.email,
        "agent_name": agent.name if agent else "N/A",
        "agent_address": parties.agency or "N/A",
        "agent_phone": agent.phone if agent else "N/A",
        "agent_email": agent.email if agent else "N/A",
        "renter_names": ", ".join(p.name for p in renters),
        "renter_address": parties.premises,
        "renter_phones": ", ".join(p.phone for p in renters),
        "renter_emails": ", ".join(p.email for p in renters),
        "start_fixed": d(spec.start_date) if fixed else "",
        "start_periodic": "" if fixed else d(spec.start_date),
        "end_date": d(spec.end_date) if spec.end_date else "",
        "rent_amount": money(spec.rent_amount),
        "rent_day": _rent_day(spec),
        "rent_day_monthly": str(spec.start_date.day)
        if spec.rent_period == "calendar_month"
        else "",
        "first_rent_date": d(spec.start_date),
        "bond_amount": money(spec.bond_amount),
        "bond_due": d(spec.timeline.bond_paid_date or spec.agreement_date),
        "payment_details": "BSB 000-000 Account 00000000",
        "emergency_name": agent.name if agent else provider.name,
        "emergency_phone": agent.phone if agent else provider.phone,
        "emergency_email": agent.email if agent else provider.email,
        "additional_terms": [f"{c.ordinal + 1}. {c.text}" for c in clauses] or ["None."],
        "provider_signature": provider.name,
        "renter_signature": ", ".join(p.name for p in renters),
        "provider_block": f"{provider.name}, {parties.premises}",
        "agent_block": (
            f"{agent.name}, {parties.agency}, {agent.phone}" if agent and parties.agency else "N/A"
        ),
        "renter_block": ", ".join(p.name for p in renters) + f", {parties.premises}",
        "period_text": _period_text(spec) if fixed else "",
        "renter_eservice": renters[0].email,
        "provider_eservice": provider.email,
        "period_week": spec.rent_period == "week",
        "period_fortnight": spec.rent_period == "fortnight",
        "period_month": spec.rent_period == "calendar_month",
    }
    ticks = {
        "box_fixed": fixed,
        "box_periodic": not fixed,
        "box_week": spec.rent_period == "week",
        "box_fortnight": spec.rent_period == "fortnight",
        "box_month": spec.rent_period == "calendar_month",
        "box_deposit": True,
        "box_provider_eservice_yes": False,
        "box_provider_eservice_no": True,
        "box_renter_eservice_yes": True,
        "box_renter_eservice_no": False,
        "box_oc_no": True,
        "box_report_provided": True,
    }
    for name in (*_FORM1_BOXES, *_PRE2021_BOXES):
        ctx[name] = TICKED if ticks.get(name, False) else EMPTY
    printed = {
        FieldName.AGREEMENT_DATE: ctx["agreement_date"],
        FieldName.START_DATE: ctx["start_fixed"] or ctx["start_periodic"],
        FieldName.RENT_AMOUNT: ctx["rent_amount"],
        FieldName.BOND_AMOUNT: ctx["bond_amount"],
    }
    if spec.end_date is not None:
        printed[FieldName.END_DATE] = ctx["end_date"]
    if spec.era is Era.PRE_2021:  # the chosen "*weekly" line is the only one left
        printed[FieldName.RENT_PERIOD] = {
            "week": "weekly", "fortnight": "fortnightly", "calendar_month": "monthly"
        }[spec.rent_period]  # fmt: skip
    else:  # the ticked box and its label
        printed[FieldName.RENT_PERIOD] = f"{TICKED} {print_period(spec.rent_period)}"
    return ctx, printed


def _rent_day(spec: CaseSpec) -> str:
    if spec.rent_period == "calendar_month":
        return f"the {spec.start_date.day}{_ordinal(spec.start_date.day)} of each month"
    return f"each {spec.start_date.strftime('%A')}"


def _ordinal(n: int) -> str:
    return "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")  # noqa: PLR2004


def _period_text(spec: CaseSpec) -> str:
    assert spec.end_date is not None  # only called for a fixed term
    months = (spec.end_date.year - spec.start_date.year) * 12 + (
        spec.end_date.month - spec.start_date.month
    )
    months += 1 if spec.end_date.day >= spec.start_date.day else 0
    return f"{months} months"


def fill(
    spec: CaseSpec, parties: Parties, clauses: Sequence[ManifestClause], rng: random.Random
) -> Filled:
    """Render one lease on the form for its era."""
    name = ERA_TEMPLATE[spec.era]
    template = DocxTemplate(str(SOURCES[name].path))
    ctx, printed = context(spec, parties, clauses, rng)
    template.render(ctx, autoescape=True)
    buf = io.BytesIO()
    template.save(buf)
    return Filled(template=name, docx=_stable_zip(buf.getvalue()), printed=printed)


# ---- LibreOffice ----------------------------------------------------------------------------


def soffice_command() -> list[str] | None:
    """`soffice` on PATH, else the `latch-corpus` image (Dockerfile.corpus), else None."""
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return [found]
    if shutil.which("docker"):
        return ["docker", "run", "--rm", "-v", "{dir}:/work", "-w", "/work", "latch-corpus"]
    return None


def convert(docx_dir: Path, names: Sequence[str]) -> None:
    """DOCX -> PDF for `names` (stems) in `docx_dir`, in one LibreOffice process."""
    command = soffice_command()
    if command is None:
        raise FormError("LibreOffice not found: install it or build Dockerfile.corpus")
    files = [f"{n}.docx" for n in names]
    if command[0].endswith("docker") or command[0] == "docker":
        argv = [c.replace("{dir}", str(docx_dir.resolve())) for c in command]
        argv += ["soffice", "--headless", "--norestore", "--convert-to", "pdf", "--outdir", "."]
        argv += files
        cwd = None
    else:
        argv = [*command, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", "."]
        argv += files
        cwd = docx_dir
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603 — fixed argv
    missing = [n for n in names if not (docx_dir / f"{n}.pdf").is_file()]
    if result.returncode != 0 or missing:
        raise FormError(f"LibreOffice failed ({result.returncode}): {result.stderr[-400:]}")


def libreoffice_version() -> str:
    """e.g. "7.4.7.2": recorded in each forms record, since it shapes every box."""
    command = soffice_command()
    if command is None:
        return "unknown"
    argv = [c.replace("{dir}", str(TEMPLATE_DIR.resolve())) for c in command]
    argv += ["soffice", "--version"] if "docker" in argv[0] else ["--version"]
    out = subprocess.run(argv, capture_output=True, text=True, check=False).stdout  # noqa: S603
    found = re.search(r"\d+\.\d+\.\d+(?:\.\d+)?", out)
    return found.group(0) if found else "unknown"


_PDF_DATES: Final = re.compile(rb"D:\d{14}(?:[+\-Z][\d']*)?")
# LibreOffice's trailer checksum hashes the original, timestamped file.
_DOC_CHECKSUM: Final = re.compile(rb"(/DocChecksum\s*/)([0-9A-Fa-f]+)")
_PDF_ID: Final = re.compile(rb"/ID\s*\[\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\]")


def normalise_pdf(pdf: bytes) -> bytes:
    """The same PDF with its creation/modification dates, file ids and LibreOffice's document
    checksum fixed, same length, so the bytes (and xref offsets) depend only on the content."""

    def date(m: re.Match[bytes]) -> bytes:
        return (FIXED_PDF_DATE + b"0" * len(m.group(0)))[: len(m.group(0))]

    def ident(m: re.Match[bytes]) -> bytes:
        a, b = m.group(1), m.group(2)
        return m.group(0).replace(a, b"0" * len(a)).replace(b, b"0" * len(b))

    def checksum(m: re.Match[bytes]) -> bytes:
        return m.group(1) + b"0" * len(m.group(2))

    return _DOC_CHECKSUM.sub(checksum, _PDF_ID.sub(ident, _PDF_DATES.sub(date, pdf)))


# ---- reading the PDF back -----------------------------------------------------------------


def read_layout(pdf: bytes) -> list[PageText]:
    """The PDF's text layer as `PageText`: words joined by " " in a line and "\\n" between
    lines, grouped by top edge (the rule `latch/extraction/text_layer.py` uses)."""
    pages: list[PageText] = []
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for number, page in enumerate(doc.pages, start=1):
            w, h = float(page.width), float(page.height)
            raw = [
                wd
                for wd in page.extract_words(use_text_flow=True, keep_blank_chars=False)
                if wd["text"].strip()
            ]
            words = [
                Word(
                    text=wd["text"],
                    x0=round(wd["x0"] / w, 6),
                    y0=round(wd["top"] / h, 6),
                    x1=round(wd["x1"] / w, 6),
                    y1=round(wd["bottom"] / h, 6),
                )
                for wd in raw
            ]
            lines: list[list[Word]] = []
            for word in words:
                if lines and abs(word.y0 - lines[-1][0].y0) < LINE_TOL:
                    lines[-1].append(word)
                else:
                    lines.append([word])
            ordered = [wd for line in lines for wd in line]
            text = "\n".join(" ".join(wd.text for wd in line) for line in lines)
            pages.append(
                PageText(page=number, source="pdf_text_layer", text=text, words=tuple(ordered))
            )
    return pages


# The words that introduce each field on the forms (both eras), lower-case. A value is boxed
# where it follows its label, so a bond equal to one month's rent is not boxed on the rent.
LABELS: Final[Mapping[FieldName, tuple[tuple[str, ...], ...]]] = {
    FieldName.AGREEMENT_DATE: (("agreement", "is", "signed"), ("agreement", "is", "made", "on")),
    FieldName.START_DATE: (("start", "date"), ("commencing", "on"), ("will", "commence", "on")),
    FieldName.END_DATE: (("end", "date"), ("ending", "on")),
    FieldName.RENT_AMOUNT: (("rent", "amount"),),
    FieldName.BOND_AMOUNT: (("bond", "amount"), ("bond", "of")),
    FieldName.RENT_PERIOD: (("paid", "per"), ("pay", "period")),
}
LABEL_REACH: Final = 16  # how many words before a value its label may start


def find_boxes(
    pages: Sequence[PageText], printed: Mapping[FieldName, str]
) -> dict[FieldName, BBox | None]:
    """Each printed value's box: the first run of words that is exactly the value and follows
    the field's label; failing that, the first such run anywhere; None if it is not printed."""
    out: dict[FieldName, BBox | None] = {}
    for name in FieldName:
        value = printed.get(name)
        out[name] = _find(pages, value, LABELS.get(name, ())) if value else None
    return out


def _find(pages: Sequence[PageText], value: str, labels: Sequence[tuple[str, ...]]) -> BBox | None:
    target = value.split()
    hits: list[tuple[bool, BBox]] = []
    for page in pages:
        texts = [w.text for w in page.words]
        low = [x.lower().strip(",.;:()") for x in texts]
        for i in range(len(texts) - len(target) + 1):
            window = texts[i : i + len(target)]
            if window != target and not (len(target) == 1 and window[0].strip(",.;") == target[0]):
                continue
            before = low[max(0, i - LABEL_REACH) : i]
            labelled = any(_contains(before, label) for label in labels)
            ws = page.words[i : i + len(target)]
            box = BBox(
                page=page.page,
                x0=min(w.x0 for w in ws),
                y0=min(w.y0 for w in ws),
                x1=max(w.x1 for w in ws),
                y1=max(w.y1 for w in ws),
            )
            if labelled:
                return box
            hits.append((labelled, box))
    return hits[0][1] if hits else None


def _contains(words: Sequence[str], phrase: tuple[str, ...]) -> bool:
    n = len(phrase)
    return any(tuple(words[k : k + n]) == phrase for k in range(len(words) - n + 1))


def print_period(period: str) -> str:
    """How each form names a rent period (for the rent_period field's box)."""
    return {"week": "week", "fortnight": "fortnight", "calendar_month": "calendar month"}[period]


__all__ = [
    "ERA_TEMPLATE",
    "SOURCES",
    "Filled",
    "FormError",
    "FormSource",
    "build_template",
    "build_templates",
    "context",
    "convert",
    "fill",
    "find_boxes",
    "libreoffice_version",
    "normalise_pdf",
    "read_layout",
    "soffice_command",
    "template_sha256",
]


def main() -> int:
    """`python -m corpus.forms`: (re)build the three templates and print their sha256."""
    for name, counts in build_templates().items():
        slots = sum(v for k, v in counts.items() if k != "boxes")
        print(f"{name}: {slots} slots, {counts['boxes']} boxes, sha256 {template_sha256(name)}")  # noqa: T201 — a CLI's output
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
