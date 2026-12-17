"""Fixtures: throwaway git repos with the package vendored in (never a real project's data/)."""
import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

KIT_PROV = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT_PROV))
import kit_provenance  # noqa: E402

PREFIX = "TST"

ADAPTER = '''
import re

def suggest_group(name, command):
    if re.search(r"build_testset\\.py", command) or name.startswith("testset-"):
        return "demo/testsets"
    return None
'''


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def commit_all(root, msg="commit"):
    git(root, "add", "-A")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", msg)


def make_project(root: Path, with_config=True, adapter=True) -> Path:
    """A git repo with proj/provenance vendored, a TST-prefixed provenance.yaml, and data/ as a real dir."""
    root.mkdir(parents=True)
    git(root, "init", "-q")
    kit_provenance.vendor(root / "proj/provenance", with_config=with_config, prefix=PREFIX, project="proj", quiet=True)
    cfg = yaml.safe_load((root / "provenance.yaml").read_text())
    cfg["default_task"] = "demo"
    if adapter:
        (root / "proj/provenance_adapter.py").write_text(ADAPTER)
        cfg["adapter"] = "proj.provenance_adapter"
    (root / "provenance.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    (root / ".gitignore").write_text("/data\n/runs/\n__pycache__/\n")
    (root / "data").mkdir()
    return root


def xp(cwd, *args, env=None, check=True):
    r = subprocess.run([sys.executable, "-m", "proj.provenance", *args], cwd=cwd, capture_output=True, text=True,
                       env={**os.environ, **(env or {}), "PYTHONPATH": str(cwd)})
    if check and r.returncode:
        raise AssertionError(r.stdout + r.stderr)
    return r


@pytest.fixture
def repo(tmp_path):
    root = make_project(tmp_path / "repo")
    commit_all(root, "init")
    return root


@pytest.fixture(scope="session")
def proj_pkg(tmp_path_factory):
    """The vendored package imported in-process (as `proj`), for unit tests."""
    root = make_project(tmp_path_factory.mktemp("inproc") / "repo")
    sys.path.insert(0, str(root))
    for m in [m for m in sys.modules if m == "proj" or m.startswith("proj.")]:
        del sys.modules[m]
    pkg = importlib.import_module("proj")
    importlib.import_module("proj.provenance")
    importlib.import_module("proj.config")
    yield pkg
    sys.path.remove(str(root))
