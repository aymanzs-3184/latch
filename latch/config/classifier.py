"""Clause classifier settings. Owner: classifier."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ClassifierSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    # keywords = the rule-based tagger; nli = zero-shot NLI model; hybrid = keyword category
    # (NLI's if no topic word), flagged if NLI or keywords flag it; llm = one OpenAI call per
    # lease; embed = sentence embeddings + logistic regression trained on labelled clauses
    # finetune = MiniLM fine-tuned end to end (bundle dir in artefact_uri, model.pt sha pinned)
    mode: Literal[
        "stub", "keywords", "nli", "hybrid", "llm", "embed", "finetune", "baseline", "onnx"
    ] = "stub"
    nli_model: str = "cross-encoder/nli-deberta-v3-base"  # nli / hybrid modes
    # llm mode: empty model / key fall back to the extraction settings (one key in .env)
    llm_model: str = ""
    llm_api_key: SecretStr | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_cassette_dir: Path = Path("latch/classifier/data/llm_cassettes")
    llm_offline: bool = False  # True = replay cassettes only, never call the API
    llm_timeout_s: float = 60.0  # per call; raise it for a slow local model (CPU Ollama)
    artefact_uri: str = ""  # s3://... or local path
    artefact_sha256: str = ""  # verified on load
    review_threshold: float | None = Field(
        default=None, ge=0, le=1
    )  # metadata threshold unless explicitly overridden
    max_length: int = Field(default=256, ge=1)
