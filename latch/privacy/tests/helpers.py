"""Build `PageText` the way the text layer does: one word per token, " " inside a line,
"\\n" between lines, monospaced boxes (so a word's box is known exactly)."""

from __future__ import annotations

import io
from collections.abc import Sequence

from PIL import Image

from latch.contracts import PageText, Word

CHAR_W = 0.01
LINE_H = 0.02
TOP = 0.05
LEFT = 0.05


def page_from_lines(
    lines: Sequence[str], *, page: int = 1, source: str = "pdf_text_layer"
) -> PageText:
    words: list[Word] = []
    kept: list[str] = []
    for li, line in enumerate(lines):
        col = 0
        tokens = []
        for token in line.split(" "):
            if token:
                x0 = LEFT + col * CHAR_W
                y0 = TOP + li * LINE_H
                words.append(
                    Word(text=token, x0=x0, y0=y0, x1=x0 + len(token) * CHAR_W, y1=y0 + 0.012)
                )
                tokens.append(token)
            col += len(token) + 1
        if tokens:
            kept.append(" ".join(tokens))
    return PageText.model_validate(
        {"page": page, "source": source, "text": "\n".join(kept), "words": words}
    )


def white_png(width: int = 200, height: int = 100, mode: str = "RGB") -> bytes:
    colours: dict[str, int | tuple[int, ...]] = {
        "RGB": (255, 255, 255),
        "L": 255,
        "RGBA": (255, 255, 255, 255),
    }
    colour = colours[mode]
    buf = io.BytesIO()
    Image.new(mode, (width, height), colour).save(buf, format="PNG")
    return buf.getvalue()
