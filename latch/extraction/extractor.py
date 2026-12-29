"""VlmExtractor: n model samples → the extracted fields with honest confidence.

Per page the model always gets the page image. Pages with a real PDF text layer
(`source="pdf_text_layer"`) also get that text: it is exact, so the model copies from it
and uses the image for layout and tick boxes. Scans and photos are image-only.
Either way `locate` then checks every money/date value against the text layer.

A prompt that predates a field (extract_v1 has no lease facts) gives that field a confident
"absent", exactly as `LeaseExtraction` reads an old saved extraction.
"""

import asyncio
import logging
from collections.abc import Sequence

from pydantic import ValidationError

from latch.config.extraction import ExtractionSettings
from latch.contracts import (
    FIELD_KINDS,
    BBox,
    DocumentRef,
    ExtractedField,
    FieldKind,
    FieldName,
    LeaseExtraction,
    PageText,
)

from . import normalise
from .confidence import agreement, final_confidence
from .errors import NotALease, VlmUnavailable
from .locate import locate
from .prompts import load_prompt
from .schema import VlmLeaseOutput, VlmLeaseOutputV2, json_schema, output_model
from .vlm.base import VLMClient

log = logging.getLogger(__name__)

# The vote of a sample that failed validation. Never a canonical value, and never allowed
# to win: junk responses must not add up to "this field is absent".
_INVALID = "<invalid sample>"


class VlmExtractor:
    """Implements Extractor."""

    def __init__(self, client: VLMClient, s: ExtractionSettings) -> None:
        self.client = client
        self.s = s
        self.model_id = client.model_id
        self.prompt_version = s.prompt_version

    async def extract(
        self, doc: DocumentRef, page_images_png: Sequence[bytes], pages: Sequence[PageText]
    ) -> LeaseExtraction:
        """`page_images_png[i]` and `pages[i]` are the same page (redacted), in page order.

        Raises NotALease if most valid samples say so; VlmUnavailable if no sample was valid.
        """
        prompt = load_prompt(self.s.prompt_version)
        shape = output_model(self.s.prompt_version)
        n_pages = min(len(page_images_png), self.s.max_pages_to_model)
        page_texts = [_text_for_model(p) for p in pages[:n_pages]]
        log.info(
            "extract_start",
            extra={
                "document_id": str(doc.document_id),
                "pages_to_model": n_pages,
                "pages_with_text": sum(t is not None for t in page_texts),
                "samples": self.s.samples,
            },
        )
        raw = await asyncio.gather(
            *(
                self.client.complete_json(
                    images_png=page_images_png[:n_pages],
                    page_texts=page_texts,
                    prompt=prompt,
                    schema=json_schema(self.s.prompt_version),
                    temperature=self.s.temperature,
                    sample_index=i,
                    document_sha256=doc.sha256 or "",
                )
                for i in range(self.s.samples)
            )
        )
        samples = [_parse(r, shape) for r in raw]
        valid = [x for x in samples if x is not None]
        if not valid:
            raise VlmUnavailable("no valid sample")
        if sum(x.is_residential_rental_agreement for x in valid) * 2 <= len(valid):
            raise NotALease()

        fields: dict[FieldName, ExtractedField] = {}
        for name in FieldName:
            votes = [_INVALID if x is None else _canonical_from(x, name) for x in samples]
            value, agree = agreement(votes)
            if value == _INVALID:
                value, agree = None, 0.0
            per_sample = tuple(None if v == _INVALID else v for v in votes)
            found, bbox = _locate(name, value, valid, pages)
            fields[name] = ExtractedField(
                name=name,
                value=value,
                source="model",
                samples=per_sample,
                agreement=agree,
                found_in_text=found,
                bbox=bbox,
                confidence=final_confidence(name, agree, found, cap=self.s.not_in_text_cap),
            )
        log.info(
            "extract_done",
            extra={
                "document_id": str(doc.document_id),
                "invalid_samples": len(samples) - len(valid),
                "confidence": {n.value: f.confidence for n, f in fields.items()},
            },
        )
        return LeaseExtraction(
            document_id=doc.document_id,
            fields=fields,
            model_id=self.client.model_id,
            prompt_version=self.s.prompt_version,
        )


def _text_for_model(p: PageText) -> str | None:
    return p.text if p.source == "pdf_text_layer" and p.text.strip() else None


def _parse(raw: dict[str, object], shape: type[VlmLeaseOutput]) -> VlmLeaseOutput | None:
    """A sample that fails validation is invalid: its field votes can never win, and it is
    left out of the is-it-a-lease vote. It never crashes the job."""
    try:
        return shape.model_validate(raw)
    except ValidationError:
        return None


def _canonical_from(x: VlmLeaseOutput, name: FieldName) -> str | None:  # noqa: PLR0911 — one return per field shape
    if name is FieldName.RENT_PERIOD:
        return normalise.period(x.rent_period)
    if name in CORE_PRINTED:
        return _from_printed(name, getattr(x, name.value).as_printed)
    if not isinstance(x, VlmLeaseOutputV2):
        return None  # this prompt version doesn't ask for lease facts: "not in this lease"
    if name is FieldName.OTHER_SECURITY_AMOUNT:
        return normalise.money_total([f.as_printed for f in x.other_security_amounts])
    if name is FieldName.BOND_LODGEMENT:
        return normalise.bond_lodgement(x.bond_lodgement)
    if name in (FieldName.ADVANCE_RENT_AMOUNT, FieldName.ADVANCE_RENT_PERIOD):
        return _advance_rent(x.advance_rent.as_printed, name)
    return _from_printed(name, getattr(x, name.value).as_printed)


# Fields read from one RawField of the same name, in every prompt version.
CORE_PRINTED = frozenset(
    {
        FieldName.RENT_AMOUNT,
        FieldName.BOND_AMOUNT,
        FieldName.AGREEMENT_DATE,
        FieldName.START_DATE,
        FieldName.END_DATE,
    }
)


def _from_printed(name: FieldName, printed: str | None) -> str | None:
    if printed is None:
        return None
    match FIELD_KINDS[name]:
        case FieldKind.MONEY:
            return normalise.money(printed)
        case FieldKind.DATE:
            return normalise.au_date(printed)
        case FieldKind.DURATION:
            return normalise.duration(printed)
        case _:
            return None


def _advance_rent(printed: str | None, name: FieldName) -> str | None:
    """One printed value feeds two fields: an amount ("$7,350") is advance_rent_amount, and
    only when no amount can be read is it tried as a period ("first 6 weeks"). It counts as
    an amount only with a $ or AUD, so the 6 of "first 6 weeks" is never $6.00."""
    if printed is None:
        return None
    amount = normalise.money(printed) if normalise.has_currency(printed) else None
    if name is FieldName.ADVANCE_RENT_AMOUNT:
        return amount
    return None if amount is not None else normalise.duration(printed)


def _locate(
    name: FieldName, value: str | None, valid: list[VlmLeaseOutput], pages: Sequence[PageText]
) -> tuple[bool | None, BBox | None]:
    """The text-layer check for one field's winning value (None = not applicable).

    other_security_amount is a sum the lease never prints, so each amount behind it is looked
    for instead: found only if every one is, boxed at the first."""
    if value is None or FIELD_KINDS[name] not in (FieldKind.MONEY, FieldKind.DATE):
        return None, None
    if name is not FieldName.OTHER_SECURITY_AMOUNT:
        return locate(name, value, pages)
    parts = _parts_behind(value, valid)
    if not parts:
        return False, None
    results = [locate(name, part, pages) for part in parts]
    return all(found for found, _ in results), results[0][1]


def _parts_behind(total: str, valid: list[VlmLeaseOutput]) -> list[str]:
    """The canonical amounts of the first sample whose deposits add up to `total`."""
    for x in valid:
        if not isinstance(x, VlmLeaseOutputV2):
            continue
        printed = [f.as_printed for f in x.other_security_amounts]
        if normalise.money_total(printed) == total:
            return [m for p in printed if p is not None and (m := normalise.money(p)) is not None]
    return []
