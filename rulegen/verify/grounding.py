"""V2 — the quote is verbatim in that exact version's stored text.

§4: "catches invented or paraphrased text; on failure the value becomes PENDING."

This is the check the whole scheme rests on. A model that invents a number has to invent a
quote to go with it, and the quote is looked for, character for character, in the text the
corpus holds for that act, that section and that version. Nothing is fuzzy-matched: a
paraphrase fails, a re-wrapped line fails, a tidied dash fails.

The one normalisation allowed is the one the corpus itself already applied
(`latch.legal.normalise`: NFKC, unified quotes and dashes, collapsed runs of whitespace). The
comparison therefore runs between two strings that have both been through it, which is why
`str.find` is enough and no tolerance is needed.
"""

from __future__ import annotations

from latch.legal.normalise import normalise
from rulegen.corpus import Corpus
from rulegen.schema import RuleExtraction
from rulegen.verify import CheckResult

NAME = "quote is verbatim in the cited version"


def check(extraction: RuleExtraction, corpus: Corpus) -> list[CheckResult]:
    """One result per value: is its quote really in the provision it names?"""
    results: list[CheckResult] = []
    for param in extraction.params:
        if param.value is None:
            # Nothing was claimed, so there is nothing to ground. A null value cannot reach
            # the rule file at all (compile.py drops the interval), so this is not a pass by
            # omission.
            results.append(
                CheckResult("V2", NAME, "not_applicable", "no value claimed", param.name)
            )
            continue
        if param.quote is None:
            results.append(
                CheckResult("V2", NAME, "failed", "value claimed with no quote", param.name)
            )
            continue

        quote = param.quote
        sections = corpus.sections(quote.act_id, quote.version_label)
        section = sections.get(quote.section_id)
        if section is None:
            results.append(
                CheckResult(
                    "V2",
                    NAME,
                    "failed",
                    f"{quote.label} is not in the corpus",
                    param.name,
                )
            )
            continue
        if normalise(quote.text) in normalise(section.text):
            results.append(CheckResult("V2", NAME, "passed", f"found in {quote.label}", param.name))
        else:
            results.append(
                CheckResult(
                    "V2",
                    NAME,
                    "failed",
                    f"not found in {quote.label}: {quote.text[:80]!r}",
                    param.name,
                )
            )
    return results


__all__ = ["NAME", "check"]
