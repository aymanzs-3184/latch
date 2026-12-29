import base64
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from latch.comparison.schema import ComparisonFile, ComparisonRequest
from latch.comparison.semantic import (
    DEFAULT_MODEL_DIR,
    FILES,
    LocalEmbedder,
    ModelUnavailable,
    verified,
)
from latch.comparison.service import ComparisonError, ComparisonService
from latch.config.extraction import ExtractionSettings
from latch.contracts import PageText, RenderedDocument
from latch.extraction.tests.pdfgen import Page, build_pdf


class FakeEmbedder:
    def encode(self, texts: Sequence[str]) -> NDArray[np.float32]:
        return np.ones((len(texts), 2), dtype=np.float32) / np.float32(np.sqrt(2))


def upload(text: str, name: str = "synthetic.pdf") -> ComparisonFile:
    data = build_pdf([Page(lines=text.split("\n"))])
    return ComparisonFile(
        filename=name, content_type="application/pdf", data_base64=base64.b64encode(data).decode()
    )


def request(old: str, new: str) -> ComparisonRequest:
    return ComparisonRequest(old=upload(old, "old.pdf"), new=upload(new, "new.pdf"))


def service() -> ComparisonService:
    return ComparisonService(ExtractionSettings(render_dpi=72), FakeEmbedder())


def test_real_pdf_pipeline_detects_changed_amount_and_preserves_both_full_texts(monkeypatch):
    def no_write(*args, **kwargs):
        pytest.fail("comparison must not write lease bytes or results")

    monkeypatch.setattr(Path, "write_bytes", no_write)
    old = (
        "1. Rental provider Alex Example and renter Sam Example\n"
        "2. Rent is $500 per week.\n3. Bond is $2000."
    )
    new = old.replace("$500", "$550")
    result = service().compare(request(old, new))
    assert result.counts == {"modified": 1, "added": 0, "removed": 0, "unchanged": 2}
    assert result.extracted_text_changed
    assert "$500" in "".join(s.text for s in result.old_text_spans)
    assert "$550" in "".join(s.text for s in result.new_text_spans)
    assert result.old.pages == result.new.pages == 1


def test_preamble_change_is_visible_even_when_segmenter_omits_it():
    old = (
        "Agreement reference ABC123\n"
        "1. Rental provider Alex Example and renter Sam Example\n2. Rent is $500 per week."
    )
    result = service().compare(request(old, old.replace("ABC123", "XYZ456")))
    assert result.extracted_text_changed
    assert "ABC123" in "".join(s.text for s in result.old_text_spans)
    assert "XYZ456" in "".join(s.text for s in result.new_text_spans)


def test_identical_file_has_no_invented_changes():
    text = "1. Rental provider Alex Example and renter Sam Example\n2. Rent is $500 per week."
    result = service().compare(request(text, text))
    assert not result.extracted_text_changed
    assert result.counts["modified"] == result.counts["added"] == result.counts["removed"] == 0


def test_a_missing_ocr_page_cannot_silently_disappear(monkeypatch):
    engine = service()
    monkeypatch.setattr(
        engine.reader,
        "_read_sync",
        lambda *a: RenderedDocument(
            pages=(PageText(page=1, text="", words=(), source="ocr"),), page_images_png=(b"",)
        ),
    )
    with pytest.raises(ComparisonError, match="unreadable_page"):
        engine.compare(request("", ""))


def test_invalid_base64_is_rejected_before_parsing():
    invalid = ComparisonFile(filename="bad.pdf", content_type="application/pdf", data_base64="!!!!")
    with pytest.raises(ComparisonError, match="invalid_file"):
        service().compare(ComparisonRequest(old=invalid, new=invalid))


def test_missing_local_model_fails_without_network(tmp_path):
    with pytest.raises(ModelUnavailable):
        LocalEmbedder(tmp_path).encode(["This must not be uploaded."])
    assert list(tmp_path.iterdir()) == []


def test_asset_checksum_rejects_modified_model(tmp_path):
    asset = tmp_path / "model.onnx"
    asset.write_bytes(b"not a model")
    assert not verified(asset, "0" * 64)


def test_docx_uses_existing_converter_then_compares_real_pdf_text(monkeypatch):
    old = upload("1. Rental provider Alex Example and renter Sam Example\n2. Rent $500 weekly.")
    rendered_pdf = base64.b64decode(old.data_base64)
    calls = []

    def converter(data, **kwargs):
        calls.append(data)
        return rendered_pdf

    monkeypatch.setattr("latch.extraction.text_layer.docx_to_pdf", converter)
    word = ComparisonFile(
        filename="synthetic.docx",
        content_type=("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        data_base64=base64.b64encode(b"synthetic word bytes").decode(),
    )
    result = service().compare(ComparisonRequest(old=old, new=word))
    assert calls == [b"synthetic word bytes"]
    assert not result.extracted_text_changed


def test_ocr_text_carries_recognition_warning(monkeypatch):
    engine = service()
    page = PageText(
        page=1, text="Synthetic rental agreement rent $500 weekly.", source="ocr", ocr_mean_conf=0.9
    )
    monkeypatch.setattr(
        engine.reader,
        "_read_sync",
        lambda *a: RenderedDocument(pages=(page,), page_images_png=(b"",)),
    )
    result = engine.compare(request("ignored", "ignored"))
    assert result.old.ocr_pages == result.new.ocr_pages == (1,)
    assert any("OCR" in warning for warning in result.warnings)


@pytest.mark.slow
def test_actual_local_model_pairs_semantic_rewording_with_network_disabled():
    if not all(verified(DEFAULT_MODEL_DIR / name, sha) for name, sha in FILES.items()):
        pytest.skip("Optional pinned weights are not installed; run comparison.prepare locally.")
    embedder = LocalEmbedder()
    vectors = embedder.encode(
        [
            "Animals need approval from the landlord.",
            "Permission from the owner is required before keeping a pet.",
            "The rent is five hundred dollars every week.",
        ]
    )
    assert vectors.shape == (3, 384)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5)
    assert float(vectors[0] @ vectors[1]) > float(vectors[0] @ vectors[2]) + 0.15
