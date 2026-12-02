#!/usr/bin/env python3
"""Zip the two shareable projects (fastna-client, fastna-gateway) for sending to FAST-NA's authors.

Everything specific to ASTRAL (seqscreen, docs, reference copies of other people's clients) stays out because only
these folders are copied. tests/test_share_bundle.py checks that nothing internal or secret leaks in and that the
bundled tests pass on their own.

Usage: python3 scripts/make_share_bundle.py [OUT_DIR]   (default: dist)
"""

from __future__ import annotations

import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROJECTS = ["fastna-client", "fastna-gateway"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", "runs", "dist", ".DS_Store"}
SKIP_SUFFIXES = {".pyc", ".sqlite3", ".sqlite3-journal"}


def _keep(path: Path) -> bool:
    return (
        path.is_file()
        and not (SKIP_PARTS & set(path.parts))
        and not any(part.endswith(".egg-info") for part in path.parts)
        and path.suffix not in SKIP_SUFFIXES
    )


def _version(project: str) -> str:
    return tomllib.loads((REPO / project / "pyproject.toml").read_text())["project"]["version"]


def build(out_dir: Path) -> tuple[Path, Path]:
    """Return (bundle folder, zip file)."""
    name = "fastna-tools-" + "-".join(f"{p.split('-')[1]}{_version(p)}" for p in PROJECTS)
    out_dir = Path(out_dir)
    bundle = out_dir / name
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)
    shutil.copy2(REPO / "scripts" / "bundle_README.md", bundle / "README.md")
    for project in PROJECTS:
        for path in sorted((REPO / project).rglob("*")):
            if _keep(path):
                target = bundle / path.relative_to(REPO)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
    archive = out_dir / f"{name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                z.write(path, Path(name) / path.relative_to(bundle))
    return bundle, archive


if __name__ == "__main__":
    folder, archive = build(Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "dist")
    print(f"bundle: {folder}\nzip:    {archive}")
