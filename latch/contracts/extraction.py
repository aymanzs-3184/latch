"""Documents, page text and the extracted fields (six core fields + lease facts)."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .types import CORE_FIELDS, Fact, FieldName, canonical, parse_fact


class DocumentRef(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    case_id: UUID
    raw_key: str  # object-store key under raw/ (24h lifecycle)
    content_type: str
    sha256: str | None = None  # filled by the pipeline after download
    page_count: int | None = None


class Word(BaseModel):
    """Coordinates normalised to [0,1], origin top-left of the page image.

    `bold` and `paragraph` are layout hints for the segmenter. They default to "unknown"
    (False / None), which is all OCR and untagged PDFs can give.
    """

    model_config = ConfigDict(frozen=True)
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    bold: bool = False  # set in a bold font (PDF text layer only)
    # Words with the same id sit in one paragraph of a tagged PDF's structure tree (e.g. a
    # converted .docx). Unique within a document, across pages. None = no structure known.
    paragraph: int | None = None


class PageText(BaseModel):
    model_config = ConfigDict(frozen=True)
    page: int = Field(ge=1)
    source: Literal["pdf_text_layer", "ocr"]
    text: str  # words joined with single spaces / newlines
    words: tuple[Word, ...] = ()
    ocr_mean_conf: float | None = None


class RenderedDocument(BaseModel):
    model_config = ConfigDict(frozen=True)
    pages: tuple[PageText, ...]
    page_images_png: tuple[bytes, ...]  # same order/length as pages; 150-200 dpi


class BBox(BaseModel):
    """Normalised [0,1] page coordinates, origin top-left."""

    model_config = ConfigDict(frozen=True)
    page: int = Field(ge=1)
    x0: float = Field(ge=0, le=1)
    y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1)
    y1: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> BBox:
        if self.x0 > self.x1 or self.y0 > self.y1:
            raise ValueError("bbox corners out of order")
        return self


class ExtractedField(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: FieldName
    value: str | None  # canonical() format, or None = absent in lease
    confidence: float = Field(ge=0, le=1)  # final, after agreement x text check
    source: Literal["model", "user"]
    samples: tuple[str | None, ...] = ()  # canonical per-sample values (model only)
    agreement: float | None = None  # 1.0 / 0.66 / 0.0
    found_in_text: bool | None = None  # None = check not applicable (enum fields)
    bbox: BBox | None = None  # from the text-layer match, never the model

    @model_validator(mode="after")
    def _canonical(self) -> ExtractedField:
        if self.value is not None and canonical(self.name, self.value) != self.value:
            raise ValueError(f"{self.name}: value not canonical: {self.value!r}")
        if self.source == "user" and self.confidence != 1.0:
            raise ValueError("user-entered fields have confidence 1.0")
        return self

    def fact(self) -> Fact | None:
        """The typed value (Decimal dollars, date, or RentPeriod), or None if absent."""
        return None if self.value is None else parse_fact(self.name, self.value)


class LeaseExtraction(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: UUID
    fields: dict[FieldName, ExtractedField]
    model_id: str
    prompt_version: str  # "extract_v1"

    @model_validator(mode="before")
    @classmethod
    def _absent_lease_facts(cls, data: Any) -> Any:  # noqa: ANN401 — pydantic's raw input
        """An extraction saved before 1.5.0 has no lease-fact fields: read each as a model
        saying "not in this lease" (value None, confidence 1.0), as that extraction did."""
        if not isinstance(data, dict) or not isinstance(data.get("fields"), dict):
            return data
        fields = dict(data["fields"])
        for name in FieldName:
            if name in CORE_FIELDS or name in fields or name.value in fields:
                continue
            fields[name] = ExtractedField(name=name, value=None, confidence=1.0, source="model")
        return {**data, "fields": fields}

    @model_validator(mode="after")
    def _all_six(self) -> LeaseExtraction:
        missing = set(CORE_FIELDS) - set(self.fields)
        if missing:
            raise ValueError(f"missing fields: {sorted(missing)}")
        return self

    def below(self, threshold: float) -> list[FieldName]:
        """Fields the student must confirm. Order = FieldName declaration order."""
        return [
            n
            for n in FieldName
            if self.fields[n].source == "model" and self.fields[n].confidence < threshold
        ]

    def with_answers(self, answers: dict[FieldName, str | None]) -> LeaseExtraction:
        """Replace fields with student answers (source='user', confidence 1.0)."""
        new = dict(self.fields)
        for n, v in answers.items():
            new[n] = ExtractedField(
                name=n,
                value=None if v is None else canonical(n, v),
                confidence=1.0,
                source="user",
                bbox=self.fields[n].bbox,
            )
        return self.model_copy(update={"fields": new})

    def facts(self, threshold: float) -> dict[str, Fact]:
        """Only values that passed the gate. The ONLY way values reach the engine."""
        out: dict[str, Fact] = {}
        for n, f in self.fields.items():
            if (f.source == "user" or f.confidence >= threshold) and (v := f.fact()) is not None:
                out[n.value] = v
        return out
