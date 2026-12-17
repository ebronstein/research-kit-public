"""Project settings: provenance.yaml (found by walking up from this package) and the optional adapter module.

This package is generic (canonical copy: research-kit/provenance/xp, vendored by `kit-provenance`). Everything
project-specific comes from here:

    project: my-project                 # name; default for wandb_project
    env_prefix: MYPROJ                  # env vars are <prefix>_RUN_DIR, <prefix>_RUN_ID, ...
    wandb_project: my-project
    default_task: math                  # first group component for `xp import` / release names
    paths:                              # relative to the repo root (the dir holding provenance.yaml)
      data: data                        # its resolved parent is the work root (data/ may be a symlink)
      runs: data/runs                   # flat index: <runs>/<run_id> -> run dir
      runs_root: runs                   # run dirs, relative to the work root: <runs_root>/<group>/<run_id>
      releases: data                    # relative to the work root: <releases>/<task>/<name>/
      experiments: experiments          # docs, INDEX.md, runs/ (manifests), datasets/ (release cards)
      configs: configs                  # used by the optional config module
    doc_prefixes: [experiments/, .claude/]   # uncommitted changes here don't make a run dirty (nor do *.md)
    external_dir: null                  # e.g. external: record the commit of each git checkout under it
    cluster_env: [MYPROJ_CLUSTER]       # env vars naming the cluster (first set one wins)
    clusters:                           # for `xp pull`
      mycluster: {host: mycluster, runs: [/scratch/me/my-project/data/runs]}
    config_module: mypkg.config         # optional: provides config_args(tokens), run_meta(cmd)
    adapter: mypkg.provenance_adapter   # optional hooks, see ADAPTER_HOOKS

Set $XP_CONFIG to use another file.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import yaml

CONFIG_NAME = "provenance.yaml"
# Hooks a project adapter module may define. Each has a default here.
ADAPTER_HOOKS = ("suggest_group", "perm_path", "config_args", "run_meta")


def _find_config() -> Path:
    if os.environ.get("XP_CONFIG"):
        return Path(os.environ["XP_CONFIG"]).resolve()
    for d in Path(__file__).resolve().parents:
        if (d / CONFIG_NAME).is_file():
            return d / CONFIG_NAME
    raise RuntimeError(f"no {CONFIG_NAME} above {Path(__file__).parent} (set XP_CONFIG); see the kit's "
                       "provenance/README.md")


CONFIG_FILE = _find_config()
CFG: dict = yaml.safe_load(CONFIG_FILE.read_text()) or {}
ROOT = CONFIG_FILE.parent

PROJECT: str = CFG.get("project") or ROOT.name
PREFIX: str = CFG.get("env_prefix") or "XP"
WANDB_PROJECT: str = CFG.get("wandb_project") or PROJECT
DEFAULT_TASK: str | None = CFG.get("default_task")
_PATHS = {"data": "data", "runs": "data/runs", "runs_root": "runs", "releases": "data", "experiments": "experiments",
          "configs": "configs", **(CFG.get("paths") or {})}
PATHS: dict[str, str] = _PATHS
DOC_PREFIXES: tuple[str, ...] = tuple(CFG.get("doc_prefixes") or ("experiments/", ".claude/"))
EXTERNAL_DIR: str | None = CFG.get("external_dir")
CLUSTER_ENV: list[str] = list(CFG.get("cluster_env") or [f"{PREFIX}_CLUSTER"])
CLUSTERS: dict[str, dict] = CFG.get("clusters") or {}

# The importable name of this package (e.g. mypkg.provenance) and how docs and messages spell the CLI.
PKG = __name__.rsplit(".", 1)[0]
CLI = f"python -m {PKG}"


def env(name: str) -> str:
    """The project's env var for `name`: env('RUN_DIR') -> 'MYPROJ_RUN_DIR'."""
    return f"{PREFIX}_{name}"


def task_example(rest: str) -> str:
    return f"{DEFAULT_TASK}/{rest}" if DEFAULT_TASK else rest


# ---- adapter -------------------------------------------------------------------------------------------------

def _import(mod: str):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(mod)


_adapter = None
_config_mod = None


def adapter():
    """The project adapter module (None if not configured). Imported lazily: it may import project code."""
    global _adapter
    if _adapter is None and CFG.get("adapter"):
        _adapter = _import(CFG["adapter"])
    return _adapter


def config_module():
    global _config_mod
    if _config_mod is None and CFG.get("config_module"):
        _config_mod = _import(CFG["config_module"])
    return _config_mod


def hook(name: str):
    """The adapter's function `name`, else the config module's (for config_args / run_meta), else the default."""
    a = adapter()
    if a is not None and hasattr(a, name):
        return getattr(a, name)
    if name in ("config_args", "run_meta"):
        c = config_module()
        if c is not None and hasattr(c, name):
            return getattr(c, name)
    return _DEFAULTS[name]


def _default_suggest_group(name: str, command: str) -> str | None:
    return None  # -> the default group, misc


def _default_perm_path(path: str) -> str:
    return path


def _default_config_args(tokens: list[str]) -> tuple[list[str], list[str]]:
    """The --config / --set values in a command line."""
    paths, sets = [], []
    it = iter(tokens)
    for t in it:
        for flag, dst in (("--config", paths), ("--set", sets)):
            if t == flag:
                dst.append(next(it, ""))
            elif t.startswith(flag + "="):
                dst.append(t.split("=", 1)[1])
    return paths, sets


def _default_run_meta(command: list[str]) -> dict:
    """The `run:` section of the --config files named in a command (later files win; no includes or ${...})."""
    import shlex
    toks = shlex.split(command[0]) if len(command) == 1 else command
    meta: dict = {}
    for p in _default_config_args(toks)[0]:
        f = Path(p) if Path(p).is_absolute() else ROOT / p
        if f.is_file():
            meta.update((yaml.safe_load(f.read_text()) or {}).get("run") or {})
    return meta


_DEFAULTS = {"suggest_group": _default_suggest_group, "perm_path": _default_perm_path,
             "config_args": _default_config_args, "run_meta": _default_run_meta}
