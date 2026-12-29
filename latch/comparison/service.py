"""Composition boundary: existing text reader/segmenter plus local semantic alignment."""

import base64
import binascii
from collections import Counter
from collections.abc import Sequence
from threading import Lock
from typing import Protocol
from uuid import uuid4

import numpy as np
from numpy.typing import NDArray

from latch.config.extraction import ExtractionSettings
from latch.contracts import DocumentRef, PageText
from latch.extraction.segment import FormSegmenter
from latch.extraction.text_layer import TextLayer

from .engine import canonical, compare_sections, text_diff
from .schema import (
    MAX_FILE_BYTES,
    ChangeKind,
    ComparisonFile,
    ComparisonRequest,
    ComparisonResult,
    DocumentSummary,
    Section,
)
from .semantic import REVISION, LocalEmbedder

MAX_SECTIONS = 300
MAX_TEXT_CHARS = 150_000
MAX_SECTION_CHARS = 12_000


class ComparisonError(Exception):
    """Safe machine-readable error; never contains a filename or document text."""


class Embedder(Protocol):
    def encode(self, texts: Sequence[str]) -> NDArray[np.float32]: ...


class ComparisonService:
    """Request-local text; the shared instance keeps only a model and a concurrency lock."""

    def __init__(self, settings: ExtractionSettings, embedder: Embedder | None = None) -> None:
        self.reader = TextLayer(settings)
        self.segmenter = FormSegmenter()
        self.embedder = embedder or LocalEmbedder()
        self.lock = Lock()

    def _read(self, upload: ComparisonFile) -> tuple[DocumentSummary, tuple[Section, ...], str]:
        try:
            data = base64.b64decode(upload.data_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ComparisonError("invalid_file") from exc
        if not data or len(data) > MAX_FILE_BYTES:
            raise ComparisonError("file_too_large")
        doc = DocumentRef(
            document_id=uuid4(), case_id=uuid4(), raw_key="", content_type=upload.content_type
        )
        rendered = self.reader._read_sync(doc, data)
        pages: Sequence[PageText] = rendered.pages
        if not pages or any(not p.text.strip() for p in pages):
            raise ComparisonError("unreadable_page")
        if sum(len(p.text) for p in pages) > MAX_TEXT_CHARS:
            raise ComparisonError("document_too_complex")
        clauses = self.segmenter.segment(doc, pages)
        # A plain document may have no recognised headings. Keep every extracted page visible.
        sections = tuple(
            Section(text=c.text, page=c.page, ordinal=i, reference=c.item_ref)
            for i, c in enumerate(clauses)
            if c.text.strip()
        )
        if not sections:
            sections = tuple(
                Section(text=p.text, page=p.page, ordinal=i) for i, p in enumerate(pages)
            )
        if len(sections) > MAX_SECTIONS or any(len(s.text) > MAX_SECTION_CHARS for s in sections):
            raise ComparisonError("document_too_complex")
        summary = DocumentSummary(
            filename=upload.filename,
            pages=len(pages),
            sections=len(sections),
            ocr_pages=tuple(p.page for p in pages if p.source == "ocr"),
        )
        return summary, sections, "\n\n".join(p.text for p in pages)

    def compare(self, request: ComparisonRequest) -> ComparisonResult:
        """Compare up to 10 MiB/20 pages per file; no file, result or embedding cache is written."""
        old_doc, old, old_text = self._read(request.old)
        new_doc, new, new_text = self._read(request.new)
        vectors = self.embedder.encode([s.text for s in (*old, *new)])
        similarities = np.asarray(vectors[: len(old)] @ vectors[len(old) :].T, dtype=np.float32)
        changes = compare_sections(old, new, similarities)
        counts: dict[ChangeKind, int] = dict.fromkeys(
            ("added", "removed", "modified", "unchanged"), 0
        )
        counts.update(Counter(c.kind for c in changes))
        warnings = [
            "Matches are suggestions. Check both originals, especially split or merged clauses."
        ]
        if old_doc.ocr_pages or new_doc.ocr_pages:
            warnings.append(
                "Some pages were read using OCR. Recognition errors may appear as changes."
            )
        matched = counts["modified"] + counts["unchanged"]
        if matched / max(len(old), len(new)) < 0.3:  # noqa: PLR2004 — low alignment warning
            warnings.append("Few sections could be matched. These may be different agreements.")
        full_changed = canonical(old_text) != canonical(new_text)
        if full_changed and not any(counts[k] for k in ("modified", "added", "removed")):
            warnings.append(
                "Text outside matched clauses changed. Review the full text differences below."
            )
        left, right = text_diff(old_text, new_text)
        return ComparisonResult(
            old=old_doc,
            new=new_doc,
            changes=changes,
            counts=counts,
            warnings=tuple(warnings),
            model_revision=REVISION,
            extracted_text_changed=full_changed,
            old_text_spans=left,
            new_text_spans=right,
        )
