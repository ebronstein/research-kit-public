"""The optional config module (vendored as proj/config.py): YAML configs over argparse defaults."""
import argparse

import pytest
import yaml

from conftest import PREFIX


@pytest.fixture
def config(proj_pkg):
    return proj_pkg.config


def parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--max-len", type=int, default=100)
    ap.add_argument("--mode", choices=["a", "b"], default="a")
    ap.add_argument("--data", nargs="+")
    return ap


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_text(yaml.safe_dump(data))
    return str(p)


def test_precedence_defaults_config_set_cli(config, tmp_path, monkeypatch):
    monkeypatch.delenv(f"{PREFIX}_RUN_DIR", raising=False)
    c = write(tmp_path, "c.yaml", {"model": "big", "n": 8, "max-len": 7, "data": ["x", "y"]})
    a = config.parse(parser(), ["--config", c, "--set", "n=9", "--max-len", "11"])
    assert (a.model, a.n, a.max_len, a.mode, a.data) == ("big", 9, 11, "a", ["x", "y"])


def test_unknown_key_and_bad_choice_fail(config, tmp_path):
    with pytest.raises(SystemExit):
        config.parse(parser(), ["--config", write(tmp_path, "u.yaml", {"model": "x", "nn": 1})])
    with pytest.raises(SystemExit):
        config.parse(parser(), ["--config", write(tmp_path, "b.yaml", {"model": "x", "mode": "z"})])


def test_include_interpolation_and_run_section(config, tmp_path, monkeypatch):
    write(tmp_path, "base.yaml", {"n": 2, "model": "small"})
    top = write(tmp_path, "top.yaml", {"include": ["base.yaml"], "n": 3,
                                       "run": {"name": "t-${model}", "group": "demo/gen/${model}"}})
    cfg = config.load([top])
    assert cfg["n"] == 3 and cfg["run"]["group"] == "demo/gen/small"
    assert config.run_meta(["python", "s.py", "--config", top])["name"] == "t-small"
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    monkeypatch.setenv(f"{PREFIX}_RUN_DIR", str(run_dir))
    a = config.parse(parser(), ["--config", top])
    saved = yaml.safe_load((run_dir / "config.yaml").read_text())
    assert a.n == 3 and saved["n"] == 3 and saved["run"]["name"] == "t-small" and "config" not in saved
    # the saved config re-runs with the same options
    b = config.parse(parser(), ["--config", str(run_dir / "config.yaml")])
    assert vars(b) | {"config": None} == vars(a) | {"config": None}


def test_typed_reference_and_set_nested(config):
    cfg = config.load([], ["a.b=3", "c=${a.b}", "d=x-${a.b}"])
    assert cfg["c"] == 3 and cfg["d"] == "x-3"


def test_pre_parser_prog_follows_prefix(config):
    assert config.PRE_PROG == f"{PREFIX.lower()}-config-pre"
