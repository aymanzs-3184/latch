"""Extraction (VLM) settings. Owner: extraction."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, SecretStr


class ExtractionSettings(BaseModel):
    model_config = ConfigDict(frozen=True)
    mode: Literal["stub", "live", "record", "replay"] = "stub"
    # openai: Chat Completions (any OpenAI-compatible server); claude-cli: `claude -p` with a
    # Claude login, model_id "claude-cli:<model>". anthropic has no client yet.
    provider: Literal["openai", "anthropic", "claude-cli"] = "openai"
    model_id: str = ""  # PINNED dated snapshot, never an alias; changing it needs an eval run
    api_key: SecretStr | None = None
    base_url: str = "https://api.openai.com/v1"
    max_output_tokens: int = 1024
    samples: int = 3
    temperature: float = 0.2
    timeout_s: float = 60.0
    confidence_threshold: float = 0.85
    not_in_text_cap: float = 0.5
    # extract_v2 (D32) also reads the lease facts. The committed eval cassettes were recorded with
    # extract_v1: replay them with LATCH_EXTRACTION__PROMPT_VERSION=extract_v1.
    prompt_version: str = "extract_v2"
    cassette_dir: Path = Path("latch/evaluation/fixtures/vlm")
    render_dpi: int = 200
    max_pages_to_model: int = 6
    tesseract_lang: str = "eng"
    tesseract_cmd: str = ""  # path to the tesseract binary; "" = find it on PATH
    docx_converter_url: str = "http://localhost:3100"  # Gotenberg, for .docx uploads
    docx_convert_timeout_s: float = 60.0
