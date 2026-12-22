"""The uv.lock overrides of the Hermes image (nix/uv-lock-overrides.json).

The image build runs nix/uv-lock-override.py on the uv.lock of the pinned Hermes source. The
script replaces the version and the files of one package. It fails when the lock does not
have the expected version, so a Hermes update that changes the package stops the build.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

NIX = Path(__file__).parent.parent / "nix"
SCRIPT = NIX / "uv-lock-override.py"
OVERRIDES = NIX / "uv-lock-overrides.json"

LOCK = """\
[[package]]
name = "other"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "demo"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }
dependencies = [
    { name = "other" },
]
sdist = { url = "https://example.org/demo-1.0.0.tar.gz", hash = "sha256:aa", size = 1, upload-time = "2026-01-01T00:00:00Z" }
wheels = [
    { url = "https://example.org/demo-1.0.0-py3-none-any.whl", hash = "sha256:bb", size = 2, upload-time = "2026-01-01T00:00:00Z" },
]

[[package]]
name = "last"
version = "2.0.0"
source = { registry = "https://pypi.org/simple" }
"""

DEMO = {
    "name": "demo",
    "from": "1.0.0",
    "to": "1.0.1",
    "reason": "test",
    "sdist": {"url": "https://example.org/demo-1.0.1.tar.gz", "hash": "sha256:cc", "size": 3,
              "upload-time": "2026-02-01T00:00:00Z"},
    "wheels": [{"url": "https://example.org/demo-1.0.1-py3-none-any.whl", "hash": "sha256:dd", "size": 4,
                "upload-time": "2026-02-01T00:00:00Z"}],
}


def run(tmp_path: Path, lock: str, overrides: list) -> subprocess.CompletedProcess:
    (tmp_path / "uv.lock").write_text(lock)
    (tmp_path / "overrides.json").write_text(json.dumps(overrides))
    return subprocess.run([sys.executable, str(SCRIPT), str(tmp_path / "uv.lock"), str(tmp_path / "overrides.json")],
                          capture_output=True, text=True, check=False)


def test_the_override_replaces_the_version_and_the_files(tmp_path):
    result = run(tmp_path, LOCK, [DEMO])
    assert result.returncode == 0, result.stderr
    lock = (tmp_path / "uv.lock").read_text()
    assert 'name = "demo"\nversion = "1.0.1"\n' in lock
    assert "demo-1.0.1.tar.gz" in lock and "sha256:cc" in lock and "sha256:dd" in lock
    assert "demo-1.0.0" not in lock and "sha256:aa" not in lock and "sha256:bb" not in lock
    # The rest of the block and the other packages do not change.
    assert '    { name = "other" },\n' in lock
    assert lock.replace("1.0.1", "").count('name = "other"\nversion = "1.0.0"') == 1
    assert lock.endswith('name = "last"\nversion = "2.0.0"\nsource = { registry = "https://pypi.org/simple" }\n')


def test_the_override_fails_when_the_lock_has_another_version(tmp_path):
    other = LOCK.replace('"demo"\nversion = "1.0.0"', '"demo"\nversion = "1.0.5"')
    result = run(tmp_path, other, [DEMO])
    assert result.returncode != 0
    assert "demo 1.0.0" in result.stderr
    assert (tmp_path / "uv.lock").read_text() == other  # the file does not change


def test_each_override_of_the_image_names_a_reason_and_pinned_files():
    overrides = json.loads(OVERRIDES.read_text())
    assert overrides, "nix/uv-lock-overrides.json is empty"
    for entry in overrides:
        assert entry["reason"] and entry["from"] != entry["to"]
        files = [entry["sdist"], *entry["wheels"]]
        for f in files:
            assert f["url"].startswith("https://files.pythonhosted.org/") and f"-{entry['to']}" in f["url"]
            assert f["hash"].startswith("sha256:") and len(f["hash"]) == 71


@pytest.mark.parametrize("name,version", [("semver", "3.1.3")])
def test_the_image_overrides_semver(name, version):
    entry = {e["name"]: e for e in json.loads(OVERRIDES.read_text())}.get(name)
    assert entry is not None and entry["to"] == version
