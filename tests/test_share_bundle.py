"""Guards the shareable bundle: nothing ASTRAL-specific, nothing secret, and each project must pass on its own.

Run from the repo root: python -m pytest tests
"""

import os
import re
import subprocess
import sys

import pytest

from scripts.make_share_bundle import PROJECTS, build


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    folder, archive = build(tmp_path_factory.mktemp("share"))
    return folder, archive


def test_bundle_holds_only_the_two_shareable_projects(bundle):
    folder, _ = bundle
    top = {p.relative_to(folder).parts[0] for p in folder.rglob("*") if p.is_file()}
    assert top == {"README.md", *PROJECTS}
    assert not list(folder.rglob("*.pyc")) and not list(folder.rglob("*.sqlite3"))


def test_bundle_text_has_no_astral_references_or_secrets(bundle):
    folder, _ = bundle
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf8", errors="ignore")
        assert not re.search(r"astral|seqscreen|mentor", text, re.I), path
        assert not re.search(r"\b\d{14}\b", text), f"long number (account id?) in {path}"
        assert not re.search(r"x-api-key['\"]?\s*[:=]\s*['\"][A-Za-z0-9_-]{16,}", text, re.I), path


@pytest.mark.parametrize("project", PROJECTS)
def test_each_bundled_project_passes_its_own_tests(bundle, project):
    folder, _ = bundle
    sources = os.pathsep.join(str(folder / p / "src") for p in PROJECTS)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=folder / project,
        env={**os.environ, "PYTHONPATH": sources},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-500:]
