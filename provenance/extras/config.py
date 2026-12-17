"""YAML configs for reusable scripts: `--config a.yaml [--config b.yaml] [--set key=value ...]`.

Optional companion of the provenance package (research-kit/provenance/extras/config.py), vendored as <pkg>/config.py
next to <pkg>/provenance/ by `kit-provenance vendor --with-config`, with `config_module: <pkg>.config` in
provenance.yaml so that `xp run` reads the `run:` section through it.

Every reusable script (data generation, training, eval, reports whose numbers go into docs) takes a config. Plain
argparse-only scripts are one-offs whose outputs are never cited.

Two ways to use it:

1. argparse scripts (most CLIs): replace `ap.parse_args()` with `config.parse(ap)`. Config keys are the argparse
   dests (`--max-len` -> `max_len`), so a config is just the script's flags as YAML. Precedence, low to high:
   script defaults < config files (in order) < --set < explicit command-line flags.
2. Nested configs (drivers that run several steps): `cfg = config.load(paths, sets)`, then `config.save(cfg)`.

Config files:
- `include: [base.yaml, ...]` merges other files first (paths relative to the including file, else to configs/).
- `${a.b}` is replaced by another key's value (a whole-string reference keeps the value's type).
- A `run:` section is metadata for `xp run`, not a script option: `name`, `purpose`, `group` (where the run dir goes,
  e.g. `<task>/eval/${model}`), `tags` (added to wandb). `xp run` reads it before starting the command,
  so `--name/--purpose/--group` can be omitted.

Under `xp run`, the resolved config is written to `<run dir>/config.yaml` (and into the manifest's `params`), so
`python <script> --config <run dir>/config.yaml` re-runs it with the same settings.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shlex
from pathlib import Path

import yaml

from .provenance import settings as _xp

ROOT = _xp.ROOT
CONFIGS = ROOT / _xp.PATHS["configs"]
PRE_PROG = f"{_xp.PREFIX.lower()}-config-pre"  # the pre-parser; the argparse capture hook skips *-config-pre
RESERVED = ("run", "include")
_REF = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def parse_set(items: list[str]) -> dict:
    """["a.b=1", "c=[1,2]"] -> {"a": {"b": 1}, "c": [1, 2]} (values parsed as YAML)."""
    out: dict = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"--set expects key=value, got {item!r}")
        key, value = item.split("=", 1)
        node = out
        *parents, leaf = key.split(".")
        for part in parents:
            node = node.setdefault(part, {})
        node[leaf] = yaml.safe_load(value)
    return out


def _find(path: str | Path, rel_to: Path | None = None) -> Path:
    p = Path(path)
    cands = [p] if p.is_absolute() else [b / p for b in (rel_to, Path.cwd(), ROOT, CONFIGS) if b is not None]
    for cand in cands:
        if cand.exists():
            return cand.resolve()
    raise FileNotFoundError(f"config {path} not found (looked relative to cwd, the repo and configs/)")


def _load_file(path: str | Path, rel_to: Path | None = None, seen: tuple = ()) -> tuple[dict, list[str]]:
    p = _find(path, rel_to)
    if p in seen:
        raise ValueError(f"config include cycle at {p}")
    data = yaml.safe_load(p.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p}: a config must be a mapping")
    cfg, files = {}, []
    for inc in data.pop("include", None) or []:
        sub, sub_files = _load_file(inc, p.parent, seen + (p,))
        cfg, files = deep_merge(cfg, sub), files + sub_files
    return deep_merge(cfg, data), files + [str(p)]


def _get(cfg: dict, dotted: str):
    node = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(f"${{{dotted}}}: no such key in the config")
        node = node[part]
    return node


def interpolate(cfg: dict) -> dict:
    """Resolve ${a.b} references (repeatedly, so references may chain)."""
    def sub(v, root):
        if isinstance(v, dict):
            return {k: sub(x, root) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x, root) for x in v]
        if isinstance(v, str):
            m = _REF.fullmatch(v)
            if m:
                return _get(root, m.group(1))
            return _REF.sub(lambda mm: str(_get(root, mm.group(1))), v)
        return v
    for _ in range(10):
        new = sub(cfg, cfg)
        if new == cfg:
            return new
        cfg = new
    raise ValueError("config references do not resolve (cycle?)")


def load(paths: list[str | Path] | None = None, sets: list[str] | None = None, base: dict | None = None) -> dict:
    """Merge base < config files < --set items, then resolve ${...}. `_sources` lists the files read."""
    cfg, files = copy.deepcopy(base or {}), []
    for path in paths or []:
        sub, sub_files = _load_file(path)
        cfg, files = deep_merge(cfg, sub), files + sub_files
    cfg = interpolate(deep_merge(cfg, parse_set(sets or [])))
    cfg["_sources"] = {"files": files, "set": list(sets or [])}
    return cfg


def config_args(tokens: list[str]) -> tuple[list[str], list[str]]:
    """The --config / --set values in a command line (for `xp run`, which reads `run:` before the command starts)."""
    paths, sets = [], []
    it = iter(tokens)
    for t in it:
        for flag, dst in (("--config", paths), ("--set", sets)):
            if t == flag:
                dst.append(next(it, ""))
            elif t.startswith(flag + "="):
                dst.append(t.split("=", 1)[1])
    return paths, sets


def run_meta(command: list[str]) -> dict:
    """The `run:` section of the config named in a command (empty if none)."""
    toks = shlex.split(command[0]) if len(command) == 1 else command
    paths, sets = config_args(toks)
    if not paths and not any(s.startswith("run.") for s in sets):
        return {}
    return load(paths, sets).get("run") or {}


def _jsonable(v):
    return json.loads(json.dumps(v, default=str))


def save(cfg: dict, name: str = "config.yaml") -> Path | None:
    """Write the resolved config into the current run dir (no-op outside `xp run`). The runner puts it in the
    manifest's `params`."""
    d = os.environ.get(_xp.env("RUN_DIR"))
    if not d:
        return None
    p = Path(d) / name
    p.write_text(yaml.safe_dump(_jsonable(cfg), sort_keys=False))
    return p


def _parsers(ap: argparse.ArgumentParser):
    yield ap
    for a in ap._actions:
        if isinstance(a, argparse._SubParsersAction):
            for sub in a.choices.values():
                yield from _parsers(sub)


def add_args(ap: argparse.ArgumentParser) -> None:
    if not any(a.dest == "config" for a in ap._actions):
        ap.add_argument("--config", action="append", default=[], metavar="YAML",
                        help=f"YAML config(s), merged in order; keys are this script's option names (see {__name__})")
        ap.add_argument("--set", dest="set_", action="append", default=[], metavar="KEY=VALUE",
                        help="override one config key (value parsed as YAML)")


def parse(ap: argparse.ArgumentParser, argv: list[str] | None = None) -> argparse.Namespace:
    """ap.parse_args() with --config/--set: config values become the parser's defaults (explicit flags still win).
    Unknown config keys are an error. Saves the resolved options (+ the `run:` section) under `xp run`."""
    add_args(ap)
    pre = argparse.ArgumentParser(add_help=False, prog=PRE_PROG)
    pre.add_argument("--config", action="append", default=[])
    pre.add_argument("--set", dest="set_", action="append", default=[])
    known, _ = pre.parse_known_args(argv)
    cfg = load(known.config, known.set_)
    sources = cfg.pop("_sources")
    run = cfg.pop("run", None) or {}
    actions = {}
    for p in _parsers(ap):
        for a in p._actions:
            if a.dest not in ("help", "config", "set_") and a.dest is not argparse.SUPPRESS:
                actions.setdefault(a.dest, []).append((p, a))
    for key, value in cfg.items():
        dest = key.replace("-", "_")
        if dest not in actions:
            ap.error(f"config key {key!r} is not an option of this script "
                     f"(options: {', '.join(sorted(actions))})")
        for p, a in actions[dest]:
            if a.choices is not None:
                for v in value if isinstance(value, list) else [value]:
                    if v not in a.choices:
                        ap.error(f"config {key}={v!r}: not one of {list(a.choices)}")
            if a.option_strings:
                a.required = False
            elif a.nargs is None:
                a.nargs = "?"
            elif a.nargs == "+":
                a.nargs = "*"
            p.set_defaults(**{dest: value})
    args = ap.parse_args(argv)
    resolved = {k: v for k, v in vars(args).items() if k not in ("config", "set_")}
    if run:
        resolved = {"run": run, **resolved}
    save(resolved)
    if os.environ.get(_xp.env("RUN_DIR")):
        from . import provenance
        provenance.record("config_sources", sources)
    return args
