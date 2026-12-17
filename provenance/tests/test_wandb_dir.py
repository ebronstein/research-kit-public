"""wandb_init keeps wandb's local files out of the code tree (else the next `xp run` there sees a dirty tree)."""
import sys
import types

import pytest

from conftest import PREFIX


class _Run:
    id, project, entity, url, name = "x", "p", "e", "u", "n"


@pytest.fixture
def provenance(proj_pkg):
    return proj_pkg.provenance


def _fake_wandb(monkeypatch, provenance):
    seen = {}

    def init(**kw):
        seen.update(kw)
        return _Run()
    monkeypatch.setitem(sys.modules, "wandb", types.SimpleNamespace(init=init))
    monkeypatch.setattr(provenance, "record", lambda *a, **k: None)
    return seen


def test_wandb_dir_defaults_to_run_dir(provenance, tmp_path, monkeypatch):
    seen = _fake_wandb(monkeypatch, provenance)
    monkeypatch.delenv("WANDB_DIR", raising=False)
    monkeypatch.delenv("WANDB_PROJECT", raising=False)
    monkeypatch.setenv(f"{PREFIX}_RUN_ID", "rid")
    monkeypatch.setenv(f"{PREFIX}_RUN_DIR", str(tmp_path))
    provenance.wandb_init()
    assert seen["dir"] == str(tmp_path / ".wandb") and (tmp_path / ".wandb").is_dir()
    assert seen["project"] == "proj" and "rid" in seen["tags"]  # wandb_project from provenance.yaml


def test_wandb_dir_respects_env_and_kwarg(provenance, tmp_path, monkeypatch):
    seen = _fake_wandb(monkeypatch, provenance)
    monkeypatch.setenv(f"{PREFIX}_RUN_ID", "rid")
    monkeypatch.setenv(f"{PREFIX}_RUN_DIR", str(tmp_path))
    monkeypatch.setenv("WANDB_DIR", "/somewhere")
    provenance.wandb_init()
    assert "dir" not in seen
    monkeypatch.delenv("WANDB_DIR")
    provenance.wandb_init(dir="/mine")
    assert seen["dir"] == "/mine"
