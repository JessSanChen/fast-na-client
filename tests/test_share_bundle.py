"""Guards the shareable bundle: nothing ASTRAL-specific, nothing secret, and it must run on its own."""

import re
import subprocess
import sys

import pytest

from scripts.make_share_bundle import build


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    folder, archive = build(tmp_path_factory.mktemp("share"))
    return folder, archive


def test_bundle_leaves_out_everything_internal(bundle):
    folder, _ = bundle
    names = {p.relative_to(folder).parts[0] for p in folder.rglob("*") if p.is_file()}
    assert names == {"README.md", "pyproject.toml", "src", "tests", "docs", "probes", "testdata"}
    assert not list(folder.rglob("seqscreen*")) and not list(folder.rglob("*.pyc"))


def test_bundle_text_has_no_astral_references_or_secrets(bundle):
    folder, _ = bundle
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf8", errors="ignore")
        assert not re.search(r"astral|seqscreen|mentor", text, re.I), path
        assert not re.search(r"\b\d{14}\b", text), f"long number (account id?) in {path}"
        assert not re.search(r"x-api-key['\"]?\s*[:=]\s*['\"][A-Za-z0-9_-]{16,}", text, re.I), path


def test_bundle_tests_pass_on_their_own(bundle):
    folder, _ = bundle
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=folder,
        env={"PYTHONPATH": str(folder / "src"), "PATH": "/usr/bin:/bin:/usr/local/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-500:]
