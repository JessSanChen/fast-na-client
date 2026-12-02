#!/usr/bin/env python3
"""Assemble the shareable fastna-client bundle from this repo and zip it.

The bundle holds only the generic client, its tests, recorded API replies and probes. Anything specific to
ASTRAL (seqscreen, example transcripts, design notes) and the reference copies of other people's clients stay out.
tests/test_share_bundle.py checks that.

Usage: python3 scripts/make_share_bundle.py [OUT_DIR]   (default: dist)
"""

from __future__ import annotations

import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

FROM_SHARE = {
    "README.md": "README.md",
    "pyproject.toml": "pyproject.toml",
}  # share/<name> -> bundle/<name>

COPY_DIRS = [
    "src/fastna_client",
    "tests/fakes",
    "tests/live",
    "tests/fixtures",
    "docs/api-snapshots",
    "probes",
]
COPY_FILES = [
    "tests/__init__.py",
    "tests/conftest.py",
    "tests/schema_contract.py",
    "tests/unit/__init__.py",
    "tests/unit/test_client.py",
    "tests/unit/test_contract.py",
    "tests/unit/test_fasta.py",
    "tests/unit/test_models.py",
    "testdata/harmless_valid.fasta",
    "testdata/make_test_fasta.py",
]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def build(out_dir: Path) -> tuple[Path, Path]:
    """Return (bundle folder, zip file)."""
    meta = tomllib.loads((REPO / "share" / "pyproject.toml").read_text())["project"]
    name = f"{meta['name']}-{meta['version']}"
    out_dir = Path(out_dir)
    bundle = out_dir / name
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)
    for source, target in FROM_SHARE.items():
        _copy(REPO / "share" / source, bundle / target)
    for folder in COPY_DIRS:
        for path in sorted((REPO / folder).rglob("*")):
            if path.is_file() and not (SKIP_PARTS & set(path.parts)) and path.suffix != ".pyc":
                _copy(path, bundle / path.relative_to(REPO))
    for file in COPY_FILES:
        _copy(REPO / file, bundle / file)
    (bundle / "tests" / "live" / "__init__.py").touch()
    archive = out_dir / f"{name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                z.write(path, Path(name) / path.relative_to(bundle))
    return bundle, archive


if __name__ == "__main__":
    folder, archive = build(Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "dist")
    print(f"bundle: {folder}\nzip:    {archive}")
