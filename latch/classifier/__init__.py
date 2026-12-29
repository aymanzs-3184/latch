"""Clause classifier (baseline + fine-tuned encoder) and the clause store.

Factories are frozen (name + signature). Replace what they return, never rename them.
"""

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from latch.config import Settings
from latch.contracts.ports import ClauseClassifier, ClauseStore

from ._stub import StubClassifier
from .baseline import BaselineClassifier
from .claude_cli import CLI_PREFIX, ClaudeCliChat
from .keywords import KeywordClassifier
from .llm import ChatClient, LlmClassifier, OpenAIChat
from .nli import DEFAULT_THRESHOLD, CrossEncoderScorer, HybridClassifier, NliClassifier
from .store import SqlClauseStore


def build_classifier(s: Settings) -> ClauseClassifier:  # noqa: PLR0911 — one branch per mode
    if s.classifier.mode == "keywords":
        return KeywordClassifier()
    if s.classifier.mode in ("nli", "hybrid"):
        threshold = s.classifier.review_threshold
        nli = NliClassifier(
            CrossEncoderScorer(s.classifier.nli_model),
            model_name=s.classifier.nli_model,
            threshold=DEFAULT_THRESHOLD if threshold is None else threshold,
        )
        return nli if s.classifier.mode == "nli" else HybridClassifier(nli)
    if s.classifier.mode == "llm":
        return build_llm(s)
    if s.classifier.mode == "finetune":
        from .finetune import FinetunedClassifier  # noqa: PLC0415

        return FinetunedClassifier(
            Path(s.classifier.artefact_uri),
            s.classifier.artefact_sha256,
            s.classifier.review_threshold,
        )
    if s.classifier.mode == "embed":
        # Imported here: sentence-transformers and sklearn are optional dependencies.
        from . import embed  # noqa: PLC0415

        model = embed.load(Path(s.classifier.artefact_uri), s.classifier.artefact_sha256)
        return embed.EmbedClassifier(
            model, embed.Encoder(model.encoder_name), s.classifier.review_threshold
        )
    if s.classifier.mode == "onnx":
        from .predict import OnnxClassifier  # noqa: PLC0415 — optional runtime dependencies

        return OnnxClassifier(
            Path(s.classifier.artefact_uri),
            s.classifier.artefact_sha256,
            s.classifier.review_threshold,
        )
    if s.classifier.mode == "baseline":
        if s.core.env == "prod":
            raise ValueError("baseline mode is for evaluation only")
        return BaselineClassifier.load(
            Path(s.classifier.artefact_uri),
            s.classifier.artefact_sha256,
            s.classifier.review_threshold,
        )
    if s.classifier.mode != "stub":
        raise NotImplementedError(f"classifier mode {s.classifier.mode!r} not implemented yet")
    return StubClassifier()


def build_llm(s: Settings) -> LlmClassifier:
    """The llm classifier; model and key default to the extraction settings.

    A `claude-cli:<model>` model id goes through the local Claude Code CLI (no API key).
    """
    c = s.classifier
    model = c.llm_model or s.extraction.model_id
    key = c.llm_api_key or s.extraction.api_key
    client: ChatClient | None = None
    if model.startswith(CLI_PREFIX) and not c.llm_offline:
        client = ClaudeCliChat(model)
    elif key is not None and key.get_secret_value() and not c.llm_offline:
        client = OpenAIChat(key.get_secret_value(), c.llm_base_url, timeout_s=c.llm_timeout_s)
    return LlmClassifier(
        client, model=model, cassette_dir=c.llm_cassette_dir, offline=c.llm_offline
    )


def build_clause_store(sm: async_sessionmaker[AsyncSession]) -> ClauseStore:
    return SqlClauseStore(sm)


__all__ = ["build_classifier", "build_clause_store"]
