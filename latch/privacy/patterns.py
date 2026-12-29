"""Compiled patterns and the label lexicon the redactor detects with. See docs/plans/privacy.md.

Every pattern here runs over one page's text, rebuilt from its word stream (`redact.py`), so a
match is a character range that maps back onto whole words.

**Era-aware labels.** A lease made before 29 March 2021 says "Tenant's name" and "Landlord's
name"; a later one says "Renter's name" and "Rental provider's name". The party vocabulary
comes from `latch.legal.eras`, so the two eras can never drift apart here.

**The never-redact guard.** Money and dates are what the extractor reads (rent, bond, the
agreement/start/end dates). A token that reads as money, or as a date outside a
date-of-birth context, is never redacted — losing one of the six fields to an over-eager
detector would break the verbatim cross-check, which is worse than useless.
"""

from __future__ import annotations

import re
from typing import Final, Literal

from latch.legal.eras import expand_terms

Kind = Literal["PERSON", "DOB", "PASSPORT", "VISA", "EMAIL", "PHONE", "ADDRESS"]

# Overlapping detections keep the longest; ties go to the kind listed first.
PRIORITY: Final[tuple[Kind, ...]] = (
    "PERSON",
    "DOB",
    "PASSPORT",
    "VISA",
    "EMAIL",
    "PHONE",
    "ADDRESS",
)

# A context-gated identifier must be this many tokens or fewer from its trigger word.
CONTEXT_TOKENS: Final = 6
# The most tokens one personal name may take ("Nguyen Thi Minh Anh" is 4).
MAX_NAME_TOKENS: Final = 6

_APOS: Final = "['\u2019]"  # ' or the typographic right quote (U+2019) Word inserts

# ---- parties ------------------------------------------------------------------------------

# "renter" and "rental provider" in both vocabularies: renter, tenant, rental provider,
# landlord. Longest first, so "rental provider" wins over a bare "renter"-ish prefix.
PARTIES: Final[tuple[str, ...]] = tuple(
    sorted(expand_terms("renter rental provider"), key=len, reverse=True)
)
_PARTY: Final = "(?:" + "|".join(re.escape(p).replace(r"\ ", r"\s+") for p in PARTIES) + ")"
# Other people a lease names.
_OTHER: Final = r"(?:agent|witness|guarantor|occupant|resident)"

# ---- PERSON / ADDRESS labels -------------------------------------------------------------

# Labels that say "a name follows". The colon is optional, because the prescribed forms
# put the label in one cell and the value in the next ("Renter's name" | "Alex Example").
_NAME_LABEL: Final = (
    r"(?:"
    rf"(?:full\s+)?name\s+of\s+(?:the\s+)?(?:{_PARTY}(?:{_APOS}s\s+agent)?|{_OTHER})"
    rf"|{_PARTY}(?:{_APOS}s|s{_APOS})?\s+(?:agent{_APOS}?s?\s+)?(?:full\s+)?name"
    rf"|{_OTHER}{_APOS}?s?\s+(?:full\s+)?name"
    r"|account\s+(?:holder\s+)?name"
    r"|property\s+manager|managing\s+agent|contact\s+person"
    rf"|signed\s+by(?:\s+the\s+{_PARTY})?"
    r")"
)
# Labels that are just a role ("Renter:", "Landlord's agent:", "Witness:"). These read as
# prose without a colon ("the renter must…"), so here the colon is required. OCR often reads a
# colon as a semicolon ("Name; Alex Example" on a scan), so ";" counts as one too.
_ROLE_LABEL: Final = rf"(?:{_PARTY}(?:\(s\)|s)?(?:{_APOS}s\s+agent)?|{_OTHER}|(?:full\s+)?name)"

NAME_LABEL_RE: Final = re.compile(rf"\b{_NAME_LABEL}\b\s*[:\-\u2013]?", re.IGNORECASE)
ROLE_LABEL_RE: Final = re.compile(rf"\b{_ROLE_LABEL}\s*[:;]", re.IGNORECASE)

# A table row's label cell, colon or not: "Tenant | Samantha Cruz". The value is in the next
# cell, which `redact.py` finds by the wide horizontal gap after the label (`CELL_GAP`), so
# prose ("Tenant must pay ...") never matches: its words are evenly spaced.
PERSON_CELL_RE: Final = re.compile(rf"^(?:{_NAME_LABEL}|{_ROLE_LABEL})\s*[:;]?$", re.IGNORECASE)
ADDRESS_CELL_RE: Final = re.compile(
    r"^(?:(?:rented\s+|rental\s+)?(?:premises|property)(?:\s+address)?|address(?:\s+\w+){0,4})"
    r"\s*[:;]?$",
    re.IGNORECASE,
)
# Wider than any space between words (about 0.005-0.02 of the page width, even justified),
# narrower than the gap between two table columns (0.08-0.2 on the external test leases).
CELL_GAP: Final = 0.04
# A role printed *under* the name it labels, as in a parties block laid out like a card:
# "Jordan Avery" / "Renter", "Morgan Ellis" / "Provider and service contact".
# Anything after the role is "and" plus lower-case words, so neither a table row ("Tenant
# Samantha Cruz") nor a heading ("Renter obligations") reads as a role.
ROLE_BELOW_RE: Final = re.compile(
    rf"^(?:(?:head\s+|sub-?)?{_PARTY}(?:\(s\)|s)?|provider|owner|{_OTHER})"
    r"(?:\s+and(?:\s+(?-i:[a-z])\S*){1,2})?$",
    re.IGNORECASE,
)
MIN_NAME_TOKENS_ABOVE_ROLE: Final = 2  # one capitalised word above a role is too often a title
# A whole street address, number to postcode: "16 Alderleaf Court, Carnegie VIC 3163",
# "Unit 8, 31 Ashgrove Place, ...", "PO Box 202, Carnegie VIC 3163". Stricter than
# `ADDRESS_LINE_RE`, for lines with no label or gap to say an address follows.
ADDRESS_FULL_RE: Final = re.compile(
    r"^(?:(?:unit|apt|flat|shop|level|lot)\s+\S+\s+|po\s+box\s+)?\d+[A-Za-z]?(?:/\d+[A-Za-z]?)?,?"
    r"\s+\S.*\b(?:VIC|NSW|QLD|SA|WA|TAS|NT|ACT)\s*\d{4}$",
    re.IGNORECASE,
)

# Address labels (P8.2, D26). The first group says whose address it is, so its colon is
# optional (a form cell); a bare "Address" needs a colon or OCR's ";" ("Address: 1 Sample St"),
# and tolerates one misread or lost letter on a scan ("adaress:", "Adress:").
# A label never spans lines ("3. Premises" heading, then "Address: ..."), hence `[ \t]+`.
ADDRESS_LABEL_RE: Final = re.compile(
    rf"\b(?:(?:address\s+for\s+service|{_PARTY}{_APOS}s\s+address(?:\s+for\s+service)?"
    rf"|address[ \t]+of[ \t]+(?:the[ \t]+)?(?:{_PARTY}|(?:rented[ \t]+|rental[ \t]+)?premises)"
    r"|(?:rented[ \t]+|rental[ \t]+)?premises[ \t]+address)\b[ \t]*[:\-\u2013]?"
    r"|a[\w@]{1,2}ress[ \t]*[:;]"
    r"|(?:rented[ \t]+|rental[ \t]+)?(?:premises|property)[ \t]*[:;])",
    re.IGNORECASE,
)
# A line that reads as an Australian street address: a street number then a capitalised word
# ("230 Sample Avenue"), or a state and postcode ("Melbourne VIC 3000"). Used only to decide
# whether the line after a label that ends its line is the label's value.
ADDRESS_LINE_RE: Final = re.compile(
    r"^\s*(?:(?:unit|apt|flat|shop|level|lot)\s*)?\d+[A-Za-z]?(?:/\d+[A-Za-z]?)?\s+[A-Z]"
    r"|\b(?:VIC|NSW|QLD|SA|WA|TAS|NT|ACT)\s*\d{4}\b",
    re.IGNORECASE,
)

# Name particles that are lower-case but still part of the name ("Van der Berg").
NAME_PARTICLES: Final[frozenset[str]] = frozenset(
    {"van", "von", "der", "den", "de", "da", "di", "del", "la", "le", "bin", "binti", "al", "el"}
)
# Capitalised words that end a name rather than continue it.
NAME_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "abn",
        "acn",
        "address",
        "agent",
        "bond",
        "date",
        "dated",
        "email",
        "fax",
        "landlord",
        "mobile",
        "phone",
        "premises",
        "rent",
        "renter",
        "rental",
        "signature",
        "signed",
        "telephone",
        "tenant",
        "witness",
        "ph",
        "tel",
        "dob",
        "passport",
        "visa",
        "n/a",
        "na",
    }
)
# Joining words between two people: "Alex Example and Jo Citizen".
NAME_JOINERS: Final[frozenset[str]] = frozenset({"and", "&"})
# Punctuation that may trail (or lead) a redacted token and is kept outside the placeholder.
EDGE_PUNCT: Final = ",.;:)]}([{\"'\u2019"

# ---- identifiers -----------------------------------------------------------------------

EMAIL_RE: Final = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# AU mobile/landline (privacy.md), widened for "(03) 9xxx xxxx" and "+61 (0)4…".
PHONE_RE: Final = re.compile(
    r"(?<![\d$])(?:\+?61[\s-]?(?:\(0\)\s?)?|\(?0)[2-478]\)?(?:[\s-]?\d){8}(?!\d)"
)
PASSPORT_RE: Final = re.compile(r"\b[A-Z]{1,2}\d{7}\b")
PASSPORT_TRIGGER_RE: Final = re.compile(r"\bpassport", re.IGNORECASE)
VISA_RE: Final = re.compile(r"(?<![\d$.,])\b\d{13}\b(?![.,]\d)")
VISA_TRIGGER_RE: Final = re.compile(r"\b(?:visa|grant)\b", re.IGNORECASE)

# ---- dates and money (DOB detection + the never-redact guard) ------------------------------

_MONTH: Final = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
    r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
DATE_RE: Final = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/.\-]\d{1,2}[/.\-](?:\d{4}|\d{2})"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\.?,?\s+\d{{4}}"
    rf"|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})\b",
    re.IGNORECASE,
)
# "date of birth" also as OCR misreads it on a scan: one wrong or lost first letter in "date"
# or "birth" ("pate of birth", "Date of pirth"), and "of" read as "ol".
DOB_TRIGGER_RE: Final = re.compile(
    r"\b(?:\w?ate\s+o[fl]\s+\w?irth|birth\s*date|d\.?o\.?b\.?|born(?:\s+on)?)(?![a-z])",
    re.IGNORECASE,
)
MONEY_RE: Final = re.compile(
    r"\$\s?\d[\d,]*(?:\.\d{1,2})?"
    r"|\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\b"
    r"|\b\d+\.\d{2}\b"
)


def is_name_token(token: str) -> bool:
    """True for a word that can be part of a personal name: "Alex", "O'Brien", "Smith-Jones",
    "J.", "der". Digits, all-lower-case words (other than particles) and form words are not."""
    core = token.strip(EDGE_PUNCT)
    if not core or token.endswith(":"):
        return False
    # A typed form-field value can arrive as one "word" with spaces in it ("Alex Example").
    parts = core.split()
    if parts[0].lower() not in NAME_PARTICLES and not parts[0][0].isupper():
        return False
    return all(_name_part(p) for p in parts)


def _name_part(part: str) -> bool:
    low = part.lower()
    if low in NAME_PARTICLES:
        return True
    if low in NAME_STOPWORDS:
        return False
    return part[0].isupper() and all(c.isalpha() or c in "'\u2019-." for c in part)


__all__ = [
    "ADDRESS_CELL_RE",
    "ADDRESS_FULL_RE",
    "ADDRESS_LABEL_RE",
    "ADDRESS_LINE_RE",
    "CELL_GAP",
    "CONTEXT_TOKENS",
    "DATE_RE",
    "DOB_TRIGGER_RE",
    "EDGE_PUNCT",
    "EMAIL_RE",
    "MAX_NAME_TOKENS",
    "MIN_NAME_TOKENS_ABOVE_ROLE",
    "MONEY_RE",
    "NAME_JOINERS",
    "NAME_LABEL_RE",
    "PARTIES",
    "PASSPORT_RE",
    "PASSPORT_TRIGGER_RE",
    "PERSON_CELL_RE",
    "PHONE_RE",
    "PRIORITY",
    "ROLE_BELOW_RE",
    "ROLE_LABEL_RE",
    "VISA_RE",
    "VISA_TRIGGER_RE",
    "Kind",
    "is_name_token",
]
