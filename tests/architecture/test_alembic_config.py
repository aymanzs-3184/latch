"""alembic.ini must find every migration branch wherever the repo is checked out.

`version_locations` is built from `%(here)s`, the repo path. With `path_separator = space`, a
checkout under a folder with a space in it (`.../FIT3195 Final/DTE203`) split into broken
paths and `alembic upgrade heads` failed with "Can't locate revision 'evaluation_0001'".
"""

import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

REPO_ROOT = Path(__file__).resolve().parents[2]
BRANCHES = ("core", "legal", "clauses", "evaluation")


@pytest.mark.parametrize("folder", ["plain", "with a space"])
def test_every_version_location_resolves(tmp_path: Path, folder: str) -> None:
    root = tmp_path / folder
    root.mkdir()
    shutil.copy(REPO_ROOT / "alembic.ini", root / "alembic.ini")
    for branch in BRANCHES:
        (root / "latch" / "db" / "migrations" / "versions" / branch).mkdir(parents=True)

    locations = Config(str(root / "alembic.ini")).get_version_locations_list()

    assert locations is not None
    assert sorted(Path(p).name for p in locations) == sorted(BRANCHES)
    assert all(Path(p).is_dir() for p in locations), locations


def test_config_is_ascii_for_any_windows_locale() -> None:
    # Alembic reads alembic.ini with encoding="locale" (PYTHONUTF8 does not override it), so a
    # UTF-8 em dash failed with UnicodeDecodeError under cp936.
    (REPO_ROOT / "alembic.ini").read_bytes().decode("ascii")


def test_the_repo_config_sees_one_head_per_branch() -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "latch" / "db" / "migrations"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == len(BRANCHES), heads
