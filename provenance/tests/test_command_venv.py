"""environment() records the command's interpreter when it is another venv on the same base python."""
import subprocess
import sys
from pathlib import Path

import importlib

import pytest


@pytest.fixture
def manifest(proj_pkg):
    return importlib.import_module("proj.provenance.manifest")


def _venv(path: Path) -> Path:
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(path)], check=True)
    return path / "bin" / "python"


def test_second_venv_on_same_base_is_recorded(tmp_path, manifest):
    b = _venv(tmp_path / "b")
    assert not manifest._same_interpreter(str(b), sys.executable)
    d = tmp_path / "run"
    d.mkdir()
    env = manifest.environment(d, [str(b), "-c", "0"], {"PATH": ""})
    assert env["command_python"]["executable"] == str(b)
    assert (d / "packages_command.txt").exists()


def test_same_venv_python_and_python3_are_one(tmp_path, manifest):
    py = _venv(tmp_path / "a")
    assert manifest._same_interpreter(str(py), str(py.parent / "python3"))
