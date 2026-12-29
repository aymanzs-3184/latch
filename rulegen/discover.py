"""Stage 3 — find the provisions behind each rule, in every version of every instrument.

Spec: `docs/plans/rule_authoring.md` §3 stage 3. `targets.yaml` gives **seeds**, not truth:
a provision can be renumbered, repealed, or push its value out into regulations, so the four
jobs here are

1. **resolve** each seed against the version of its instrument in force on a date;
2. **re-find** a seed that has been renumbered (`SequenceMatcher.ratio() >= 0.6`, same Part);
3. **follow cross-references** — "section 33", "regulation 17", and the one that actually
   matters, "the prescribed amount", which is how s 31's bond threshold lives in reg 17;
4. **sweep for keywords**, so a provision the seeds never mention shows up as an
   `unexpected_candidate` instead of being silently left out of the source set.

Output: one `Snapshot` per rule per candidate date, written to `out/targets/<rule_id>.json`.
Stage 4 (`intervals.py`) collapses the snapshots whose target texts are identical, which is
why this stage can afford to walk every commencement date of every instrument: over-walking
costs time, and under-walking would miss a boundary.

Nothing here decides anything legal. It decides only *which text to read*.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Final, Protocol

import yaml

from rulegen import resolutions
from rulegen.corpus import Corpus, Section
from rulegen.resolutions import Resolutions

log = logging.getLogger(__name__)

# How similar a candidate must be to the old text before we accept it as the same provision
# renumbered. 0.6 is the figure in rule_authoring.md §3.
RENUMBER_THRESHOLD: Final = 0.6
# Only the most similar few candidates get the expensive ratio(); quick_ratio() ranks them.
RENUMBER_SHORTLIST: Final = 25
# How many distinct keywords make a section an unexpected candidate.
MIN_KEYWORDS: Final = 2

# "section 33", "s 31", "ss. 405", "regulation 17", "reg 40". The trailing \b keeps
# "section 3" from matching inside "section 31".
_REF_RE: Final = re.compile(
    r"\b(?P<kind>sections?|ss?|regulations?|regs?)\.?\s*(?P<num>\d+[A-Z]{0,4})\b",
    re.IGNORECASE,
)
# A regulation citing the Act says so: "section 31(3) of the Act".
_OF_THE_ACT: Final = re.compile(r"of\s+the\s+(principal\s+)?act\b", re.IGNORECASE)
# Every section a regulation cites "of the Act", lists included: "section 31(3) of the Act",
# "sections 34(1)(a) and 40 of the Act", "section 152(1) and (2) of the Act". The list is
# taken generously and its ids picked out by _SECTION_ID (a number not inside brackets),
# because a citation read too widely can only keep a regulation in, never leave it out.
_ACT_CITATION: Final = re.compile(
    r"\b(?i:sections?|ss?)\.?\s+(?P<list>\d+[A-Z]{0,4}[^.;]{0,60}?)"
    r"\s+of\s+the\s+(?:principal\s+)?Act\b"
)
_SECTION_ID: Final = re.compile(r"(?<![(\w])\d+[A-Z]{0,4}(?![a-z])")
# The slot that sends a value out of the Act and into the regulations.
_PRESCRIBED: Final = re.compile(r"\bprescribed\b", re.IGNORECASE)

# How a value found through "the prescribed amount" is labelled in `Target.via`.
VIA_SEED: Final = "seed"


# ---- targets.yaml ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Seed:
    act_id: str
    section_id: str


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """One value the extractor must fill, and the unit it is measured in.

    `only_with` ("act_id/section_id", ...) limits the param to the intervals whose source set
    includes one of those provisions: the value exists only where that provision does (reg 9 of
    the 2019 Regulations prescribes a threshold nowhere else). Empty means every interval.
    Asking for it elsewhere would make every other interval's request, and so its cassette key,
    different, and a value that cannot exist there would come back None and block the rule.
    """

    name: str
    unit: str
    required: bool = True
    only_with: tuple[str, ...] = ()

    def applies_to(self, targets: Iterable[_HasProvision]) -> bool:
        """True when this param is read from an interval with these source provisions."""
        if not self.only_with:
            return True
        present = {f"{t.act_id}/{t.section_id}" for t in targets}
        return any(p in present for p in self.only_with)


class _HasProvision(Protocol):
    @property
    def act_id(self) -> str: ...
    @property
    def section_id(self) -> str: ...


@dataclass(frozen=True, slots=True)
class RuleTargetSpec:
    """One rule's entry in `targets.yaml`."""

    rule_id: str
    seeds: tuple[Seed, ...]
    params: tuple[ParamSpec, ...]
    keywords: tuple[str, ...] = ()
    follow_refs: int = 1
    exclude_parts: tuple[str, ...] = ()
    # "act_id/section_id" entries a reviewer has classified as a neighbouring provision
    # rather than a source of this rule's values. See `_sweep`.
    acknowledged: frozenset[str] = frozenset()
    template: str = ""
    secondary: tuple[str, ...] = ()
    # Structural resolutions, displaced periods and split points (rulegen/resolutions.py, D21).
    resolutions: Resolutions = field(default_factory=Resolutions)

    @property
    def seed_instruments(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(s.act_id for s in self.seeds))

    def params_for(self, targets: Iterable[_HasProvision]) -> tuple[ParamSpec, ...]:
        """The params an interval with these source provisions is read for (`only_with`)."""
        listed = tuple(targets)
        return tuple(p for p in self.params if p.applies_to(listed))

    @property
    def parameterless(self) -> bool:
        """`params: {}`: the rule has no value to read (the provision itself is the rule), so no
        route reads it; its versions come straight from discovery (`compile.no_reading`)."""
        return not self.params


def load_targets(path: Path) -> dict[str, RuleTargetSpec]:
    """Read `targets.yaml`. Insertion order is kept, so every output is deterministic."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    resolved_by = str(raw.get("resolved_by", ""))
    out: dict[str, RuleTargetSpec] = {}
    for rule_id, entry in raw["rules"].items():
        out[rule_id] = RuleTargetSpec(
            rule_id=rule_id,
            seeds=tuple(Seed(**s) for s in entry["seeds"]),
            params=tuple(
                ParamSpec(
                    name=name,
                    unit=p["unit"],
                    required=bool(p.get("required", True)),
                    only_with=tuple(p.get("only_with", ())),
                )
                for name, p in entry.get("params", {}).items()
            ),
            keywords=tuple(entry.get("keywords", ())),
            follow_refs=int(entry.get("follow_refs", 1)),
            exclude_parts=tuple(entry.get("exclude_parts", ())),
            acknowledged=frozenset(entry.get("acknowledged", {})),
            template=entry.get("template", ""),
            secondary=tuple(entry.get("secondary", ())),
            resolutions=resolutions.parse(entry, resolved_by),
        )
    return out


# ---- what discovery produces ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Target:
    """One provision a rule's values may be read from, at one point in time."""

    act_id: str
    section_id: str
    version_label: str
    text_sha: str
    via: tuple[str, ...]  # every route that reached it: "seed", "ref:…", "renumbered:…"

    @property
    def key(self) -> tuple[str, str]:
        return (self.act_id, self.section_id)

    def to_json(self) -> dict[str, Any]:
        return {
            "act_id": self.act_id,
            "section_id": self.section_id,
            "version_label": self.version_label,
            "text_sha": self.text_sha,
            "via": list(self.via),
        }

    @staticmethod
    def from_json(row: Mapping[str, Any]) -> Target:
        return Target(
            act_id=row["act_id"],
            section_id=row["section_id"],
            version_label=row["version_label"],
            text_sha=row["text_sha"],
            via=tuple(row["via"]),
        )


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A rule's complete source set on one date."""

    rule_id: str
    on: date
    versions: dict[str, str]  # act_id -> version label in force, for instruments reached
    commencing: dict[str, str]  # act_id -> version label whose commencement is this date
    targets: tuple[Target, ...]  # sorted by (act_id, section_id)
    renumbered: dict[str, str] = field(default_factory=dict)  # "act_id/old" -> new id
    missing_seeds: tuple[str, ...] = ()
    unexpected_candidates: tuple[str, ...] = ()

    @property
    def no_source(self) -> bool:
        """True when not one seed could be resolved: the rule has no law to stand on here."""
        return not self.targets

    @property
    def sha_tuple(self) -> tuple[tuple[str, str, str], ...]:
        """The fingerprint stage 4 watches. A rule's text changes exactly when this does."""
        return tuple((t.act_id, t.section_id, t.text_sha) for t in self.targets)

    def to_json(self) -> dict[str, Any]:
        return {
            "on": self.on.isoformat(),
            "versions": self.versions,
            "commencing": self.commencing,
            "targets": [t.to_json() for t in self.targets],
            "renumbered": self.renumbered,
            "missing_seeds": list(self.missing_seeds),
            "unexpected_candidates": list(self.unexpected_candidates),
        }

    @staticmethod
    def from_json(rule_id: str, row: Mapping[str, Any]) -> Snapshot:
        return Snapshot(
            rule_id=rule_id,
            on=date.fromisoformat(row["on"]),
            versions=dict(row["versions"]),
            commencing=dict(row["commencing"]),
            targets=tuple(Target.from_json(t) for t in row["targets"]),
            renumbered=dict(row["renumbered"]),
            missing_seeds=tuple(row["missing_seeds"]),
            unexpected_candidates=tuple(row["unexpected_candidates"]),
        )


def write_snapshots(rule_id: str, snapshots: Sequence[Snapshot], out_dir: Path) -> Path:
    """`out/targets/<rule_id>.json`. Sorted keys + LF, so a re-run is byte-identical (V13)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{rule_id}.json"
    payload = {"rule_id": rule_id, "snapshots": [s.to_json() for s in snapshots]}
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    return path


def read_snapshots(path: Path) -> list[Snapshot]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rule_id = payload["rule_id"]
    return [Snapshot.from_json(rule_id, row) for row in payload["snapshots"]]


# ---- discovery ------------------------------------------------------------------------


def discover_rule(
    spec: RuleTargetSpec,
    corpus: Corpus,
    *,
    grid: Sequence[date] | None = None,
    regulation_ids: Sequence[str] = (),
    principal_acts: Mapping[str, str] | None = None,
) -> list[Snapshot]:
    """One `Snapshot` per candidate date, oldest first.

    `grid` defaults to every commencement date of every instrument in the corpus: a rule's
    text can only change on one of those, and stage 4 collapses the dates where it didn't.
    `regulation_ids` are the instruments "the prescribed amount" may point into.
    """
    dates = list(grid) if grid is not None else corpus.commencement_dates()
    return [
        discover_on(spec, corpus, on, regulation_ids=regulation_ids, principal_acts=principal_acts)
        for on in dates
    ]


def discover_on(
    spec: RuleTargetSpec,
    corpus: Corpus,
    on: date,
    *,
    regulation_ids: Sequence[str] = (),
    principal_acts: Mapping[str, str] | None = None,
) -> Snapshot:
    """The rule's source set on one date."""
    acts = dict(principal_acts or {})
    parts = _Parts(corpus, on, acts)
    found: dict[tuple[str, str], Target] = {}
    renumbered: dict[str, str] = {}
    missing: list[str] = []

    # 1-2. Seeds, with a renumbering search when a seed has gone.
    for seed in spec.seeds:
        meta = corpus.version_on(seed.act_id, on)
        if meta is None:
            continue  # the instrument is not in force on this date; not a problem
        sections = corpus.sections(seed.act_id, meta.version_label)
        if not sections:
            continue  # no text layer for this version (PDF-only)
        section = sections.get(seed.section_id)
        via = VIA_SEED
        if section is None:
            section = _find_renumbered(spec, corpus, seed, sections, parts)
            if section is None:
                missing.append(f"{seed.act_id}/{seed.section_id}")
                continue
            renumbered[f"{seed.act_id}/{seed.section_id}"] = section.section_id
            via = f"renumbered:{seed.section_id}"
        _add(found, section, via)

    # 3. Cross-references, breadth-first, up to follow_refs hops.
    frontier = list(found.values())
    for _hop in range(spec.follow_refs):
        if not frontier:
            break
        frontier = _follow(
            spec,
            corpus,
            on,
            frontier,
            found=found,
            regulation_ids=regulation_ids,
            principal_acts=acts,
            parts=parts,
        )

    targets = tuple(sorted(found.values(), key=lambda t: (t.act_id, _sort_key(t.section_id))))

    # 4. Keyword sweep over the instruments the rule actually reached.
    reached = tuple(dict.fromkeys(t.act_id for t in targets)) or spec.seed_instruments
    versions = {
        act_id: meta.version_label
        for act_id in reached
        if (meta := corpus.version_on(act_id, on)) is not None
    }
    candidates = _sweep(spec, corpus, versions, {t.key for t in targets}, parts)

    return Snapshot(
        rule_id=spec.rule_id,
        on=on,
        versions=versions,
        commencing={
            act_id: label
            for act_id, label in corpus.versions_commencing_on(on).items()
            if act_id in versions
        },
        targets=targets,
        renumbered=renumbered,
        missing_seeds=tuple(sorted(missing)),
        unexpected_candidates=candidates,
    )


def _add(found: dict[tuple[str, str], Target], section: Section, via: str) -> None:
    """Record a target, merging the routes if it was already reached another way."""
    key = (section.act_id, section.section_id)
    existing = found.get(key)
    routes = tuple(sorted({*(existing.via if existing else ()), via}))
    found[key] = Target(
        act_id=section.act_id,
        section_id=section.section_id,
        version_label=section.version_label,
        text_sha=section.text_sha,
        via=routes,
    )


def _sort_key(section_id: str) -> tuple[int, str]:
    """ "31" before "44A" before "405" — numeric part first, so ordering is legal order."""
    digits = "".join(c for c in section_id if c.isdigit())
    return (int(digits) if digits else 0, section_id)


# ---- 2. renumbering -------------------------------------------------------------------


def _find_renumbered(
    spec: RuleTargetSpec,
    corpus: Corpus,
    seed: Seed,
    sections: Mapping[str, Section],
    parts: _Parts,
) -> Section | None:
    """The section in this version that is the seed, moved.

    Compared against the seed's text in the nearest version where it did exist (the latest
    earlier one, or failing that the earliest later one). Candidates are restricted to the
    same Part, because a provision does not usually cross Parts when it is renumbered — and
    a same-numbered provision in the rooming-house Part is exactly the false match
    `exclude_parts` exists to prevent.
    """
    reference = _nearest_text(corpus, seed, next(iter(sections.values())).version_label)
    if reference is None:
        return None
    pool = [s for s in sections.values() if not _excluded(spec, s, parts)]
    if reference.part:
        same_part = [s for s in pool if s.part == reference.part]
        pool = same_part or pool

    target = reference.text
    shortlist = sorted(
        pool,
        key=lambda s: difflib.SequenceMatcher(None, target, s.text).quick_ratio(),
        reverse=True,
    )[:RENUMBER_SHORTLIST]
    best: Section | None = None
    best_ratio = 0.0
    for candidate in shortlist:
        ratio = difflib.SequenceMatcher(None, target, candidate.text).ratio()
        if ratio > best_ratio:
            best, best_ratio = candidate, ratio
    if best is None or best_ratio < RENUMBER_THRESHOLD:
        return None
    log.info(
        "%s: %s s%s looks renumbered to s%s in v%s (ratio %.2f)",
        spec.rule_id,
        seed.act_id,
        seed.section_id,
        best.section_id,
        best.version_label,
        best_ratio,
    )
    return best


def _nearest_text(corpus: Corpus, seed: Seed, version_label: str) -> Section | None:
    """The seed's own text in the version nearest to `version_label` that still had it."""
    labels = [v.version_label for v in corpus.versions(seed.act_id)]
    if version_label not in labels:
        return None
    i = labels.index(version_label)
    for j in [*range(i - 1, -1, -1), *range(i + 1, len(labels))]:
        section = corpus.sections(seed.act_id, labels[j]).get(seed.section_id)
        if section is not None:
            return section
    return None


# ---- 3. cross-references --------------------------------------------------------------


def _follow(
    spec: RuleTargetSpec,
    corpus: Corpus,
    on: date,
    frontier: Sequence[Target],
    *,
    found: dict[tuple[str, str], Target],
    regulation_ids: Sequence[str],
    principal_acts: Mapping[str, str],
    parts: _Parts,
) -> list[Target]:
    """One hop: every provision the frontier's text points at. Returns the new frontier."""
    added: list[Target] = []
    for target in frontier:
        source = corpus.section_on(target.act_id, target.section_id, on)
        if source is None:
            continue
        for section, via in _references(
            spec,
            corpus,
            on,
            source,
            regulation_ids=regulation_ids,
            principal_acts=principal_acts,
            parts=parts,
        ):
            if section.key in found:
                _add(found, section, via)  # merge the route; don't re-walk it
                continue
            _add(found, section, via)
            added.append(found[section.key])
    return added


def _references(
    spec: RuleTargetSpec,
    corpus: Corpus,
    on: date,
    source: Section,
    *,
    regulation_ids: Sequence[str],
    principal_acts: Mapping[str, str],
    parts: _Parts,
) -> list[tuple[Section, str]]:
    """Provisions `source` points at: numbered references, then the prescribed-amount hop.

    Resolution is deliberately narrow, because a wrong hop quietly widens the source set:

    - "regulation 17" from the Act → the regulations in force on this date;
    - "section 31 **of the Act**" from a regulation → that regulation's *principal* Act, not
      every Act in the corpus (otherwise s 31 of the Interpretation of Legislation Act gets
      pulled in, which is a real provision about something else entirely);
    - "section 33" with no qualifier → the same instrument;
    - "of the Act" inside an Act → some other Act, which is out of scope, so it is dropped.
    """
    out: list[tuple[Section, str]] = []
    is_regulation = source.act_id in regulation_ids
    for match in _REF_RE.finditer(source.text):
        kind = match["kind"].lower()
        tail = source.text[match.end() : match.end() + 40]
        names_the_act = _OF_THE_ACT.search(tail) is not None
        if kind.startswith(("regulation", "reg")):
            act_ids: Iterable[str] = [source.act_id] if is_regulation else regulation_ids
        elif names_the_act and is_regulation:
            principal = principal_acts.get(source.act_id)
            if principal is None:
                continue
            act_ids = [principal]
        elif names_the_act:
            continue  # "of the Act" inside an Act means a different Act; out of scope
        else:
            act_ids = [source.act_id]
        for act_id in act_ids:
            section = corpus.section_on(act_id, match["num"], on)
            if section is None or _excluded(spec, section, parts):
                continue
            out.append((section, f"ref:{source.act_id}/{source.section_id}"))

    out.extend(_prescribed(spec, corpus, on, source, regulation_ids=regulation_ids, parts=parts))
    return out


def _prescribed(
    spec: RuleTargetSpec,
    corpus: Corpus,
    on: date,
    source: Section,
    *,
    regulation_ids: Sequence[str],
    parts: _Parts,
) -> list[tuple[Section, str]]:
    """Follow "the prescribed amount" out of an Act section into the regulations.

    There is no number to follow, so the hop runs backwards: Victorian regulations say which
    provision they are prescribing for — "For the purposes of section 31(3) of the Act, the
    prescribed amount is $900" — so we look for a regulation, in force on this date, that
    names this section and uses the word "prescribed". That is how `vic.bond.maximum` reaches
    `rtr2021vic` reg 17 without reg 17 ever being written down as the place to look.
    """
    if source.act_id in regulation_ids or not _PRESCRIBED.search(source.text):
        return []
    back_ref = re.compile(
        r"\b(?:sections?|ss?)\.?\s*" + re.escape(source.section_id) + r"\b", re.IGNORECASE
    )
    out: list[tuple[Section, str]] = []
    for act_id in regulation_ids:
        meta = corpus.version_on(act_id, on)
        if meta is None:
            continue
        for section in corpus.sections(act_id, meta.version_label).values():
            if _excluded(spec, section, parts):
                continue
            if back_ref.search(section.text) and _PRESCRIBED.search(section.text):
                out.append((section, f"prescribed:{source.act_id}/{source.section_id}"))
    return out


# ---- 4. keyword sweep -----------------------------------------------------------------


def _sweep(
    spec: RuleTargetSpec,
    corpus: Corpus,
    versions: Mapping[str, str],
    already: set[tuple[str, str]],
    parts: _Parts,
) -> tuple[str, ...]:
    """Provisions that look like they belong to this rule but are not in its source set.

    A non-empty list blocks `machine_verified` for the rule (§4 status assignment): it means
    the source set may be incomplete, and a rule built on an incomplete source set can be
    confidently wrong.

    The test is `MIN_KEYWORDS` distinct keywords in the section's **own heading**. Searching
    the body was tried first and is useless: "rent" and "notice" appear in hundreds of the
    Act's sections, so the sweep flagged 87 candidates for the rent-increase rules and the
    gate it feeds would have been permanently shut, which tells a reviewer nothing. A
    provision that really is about this rule says so in its heading — s 44 "Rent increases",
    s 406 "Duty to pay bond to Authority" — so the heading is where to look.

    Provisions in `spec.acknowledged` have been read and classified as belonging to a
    neighbouring question rather than this rule. They are listed, with a reason, in
    `targets.yaml`; anything **not** on that list is a new candidate and still blocks.
    """
    if not spec.keywords:
        return ()
    needles = [k.lower() for k in spec.keywords]
    hits: list[str] = []
    for act_id, version_label in sorted(versions.items()):
        for section in corpus.sections(act_id, version_label).values():
            key = f"{act_id}/{section.section_id}"
            if (act_id, section.section_id) in already or _excluded(spec, section, parts):
                continue
            if key in spec.acknowledged:
                continue
            heading = section.heading.lower()
            if sum(1 for n in needles if n in heading) < MIN_KEYWORDS:
                continue
            hits.append(f"{act_id} s{section.section_id}: {section.heading}")
    return tuple(sorted(hits))


def act_citations(text: str) -> tuple[str, ...]:
    """Section ids a regulation cites "of the Act", in order of first mention, no repeats.

    "For the purposes of sections 34(1)(a) and 40 of the Act" → `("34", "40")`;
    "section 152(1) and (2) of the Act" → `("152",)` (a bracketed number is a subsection).
    """
    ids: list[str] = []
    for match in _ACT_CITATION.finditer(text):
        ids.extend(m.group(0) for m in _SECTION_ID.finditer(match["list"]))
    return tuple(dict.fromkeys(ids))


@dataclass(slots=True)
class _Parts:
    """Which Part(s) a provision belongs to on one date: its own, or the ones it inherits.

    The Act's DOCX labels every Part; the Regulations' DOCX labels none (confirmed on
    `rtr2021vic` v009, whose table of provisions lists no Parts either). Without help, then,
    `exclude_parts` can never match a regulation, and the site-agreement copy of the bond
    threshold (reg 78, "for the purposes of section 206K(2) of the Act") reaches the keyword
    sweep as an unexpected candidate. But every regulation says which Act section it serves,
    so a Part-less regulation **inherits the Parts of the principal-Act sections it cites**,
    each as it stood on this date.
    """

    corpus: Corpus
    on: date
    principal_acts: Mapping[str, str]
    _cache: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)

    def of(self, section: Section) -> tuple[str, ...]:
        """The Part headings `section` sits in. Empty when it cannot be placed.

        A regulation is placed only when every section it cites resolves to a provision with a
        Part. If even one cannot be found, the answer is "unknown" (empty), never a guess from
        the citations that did resolve: an unknown Part is never excluded.
        """
        if section.part:
            return (section.part,)
        principal = self.principal_acts.get(section.act_id)
        if principal is None:
            return ()
        key = section.key
        if key not in self._cache:
            parts: list[str] = []
            for section_id in act_citations(section.text):
                cited = self.corpus.section_on(principal, section_id, self.on)
                if cited is None or not cited.part:
                    parts = []
                    break
                parts.append(cited.part)
            self._cache[key] = tuple(dict.fromkeys(parts))
        return self._cache[key]


def _excluded(spec: RuleTargetSpec, section: Section, parts: _Parts) -> bool:
    """True for a provision in a Part about a different kind of tenancy.

    The Act carries parallel rent-increase and bond regimes for rooming houses (Part 3),
    caravan parks (Parts 4 and 14), site agreements (Part 4A) and specialist disability
    accommodation (Part 12A). They are real law, and they are not these rules: the renter of
    a flat is not governed by s 498ZB just because it is also headed "Notice of increase in
    rent".

    The test is on the **Part** only, not the Division. Each parallel regime occupies a whole
    Part, so Part granularity is exactly right — and matching Divisions too would wrongly
    exclude Part 1's "Application of Act to residential rental agreements, rooming houses and
    caravan parks", which is a provision about our renter as much as anyone's.

    A regulation is placed through `parts` (see `_Parts`) and excluded only when **every**
    Part it inherits is excluded. One that serves both a renter's section and a caravan-park
    section stays in, and so does one whose citations cannot all be placed.
    """
    placed = parts.of(section)
    if not placed:
        return False
    needles = [p.lower() for p in spec.exclude_parts]
    return all(any(n in part.lower() for n in needles) for part in placed)


__all__ = [
    "MIN_KEYWORDS",
    "RENUMBER_THRESHOLD",
    "ParamSpec",
    "RuleTargetSpec",
    "Seed",
    "Snapshot",
    "Target",
    "act_citations",
    "discover_on",
    "discover_rule",
    "load_targets",
    "read_snapshots",
    "write_snapshots",
]
