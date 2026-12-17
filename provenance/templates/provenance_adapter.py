"""Provenance adapter: project hooks for the vendored provenance package. Point provenance.yaml's `adapter:` here.

Every hook is optional; delete the ones you don't need (the package's defaults are in settings.py).
Keep this module light: the xp CLI imports it.
"""
from __future__ import annotations

import re


def suggest_group(name: str, command: str) -> str | None:
    """The run-dir group (`<task>/<area>[/<name>]`) for a run with no --group / config run.group / $<PREFIX>_RUN_GROUP.
    None means the default group, `misc`."""
    if re.search(r"scripts/eval/", command):
        return "math/eval"
    return None


def perm_path(path: str) -> str:
    """Map a resolved path to the name it should be recorded under (e.g. a TTL mirror back to its permanent path)."""
    return path


# config_args(tokens) -> (config paths, --set items) and run_meta(cmd) -> the config's `run:` section: by default
# from provenance.yaml's config_module, else a plain reader of --config files' `run:` sections.
