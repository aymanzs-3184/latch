"""`python -m latch.api.openapi` — writes the committed openapi.json snapshot (sorted keys).

The web client generates its TS types from this file; tests fail if it drifts.
"""

import json
from pathlib import Path
from typing import Final

from latch.config import Settings

from .main import create_app

SNAPSHOT: Final = Path(__file__).with_name("openapi.json")


def render() -> str:
    schema = create_app(Settings()).openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    SNAPSHOT.write_text(render(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
