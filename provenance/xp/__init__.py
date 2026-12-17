"""Experiment provenance. Runs, experiments and campaigns; see experiments/README.md for the rules.

Generic package, vendored from research-kit/provenance/xp (`kit-provenance`); project settings are in
provenance.yaml and the optional adapter (settings.py). Don't edit the vendored copy in place without porting the
change back to the kit (`kit-provenance diff`).

A *run* is one command executed through `python -m <pkg>.provenance run ... -- <cmd>`. The runner records git state,
environment, inputs and outputs in data/runs/<run_id>/manifest.json, with a committed copy in
experiments/runs/<run_id>.json. Scripts executed inside a run use the helpers below; outside a run they fall back to
their defaults, so scripts stay usable for quick untracked work.
"""
import json
import os
from pathlib import Path

from .manifest import file_info
from .settings import WANDB_PROJECT, env as _env


def run_dir() -> Path | None:
    """The current run's directory, or None when not running under `xp run`."""
    d = os.environ.get(_env("RUN_DIR"))
    return Path(d) if d else None


def out_path(name: str, default: str | Path | None = None) -> Path:
    """Where a script should write output `name`: inside the run dir under a run, else `default`."""
    d = run_dir()
    if d is not None:
        p = d / name
    elif default is not None:
        p = Path(default)
    else:
        raise ValueError(f"not running under `xp run` and no default path for {name}")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def input(path: str | Path) -> Path:  # noqa: A001 (mirrors open(); reads as `open(provenance.input(p))`)
    """Declare a data file the script reads (hashed now, listed in the manifest). Returns the path unchanged."""
    d = run_dir()
    if d is not None:
        with open(d / "inputs.jsonl", "a") as f:
            f.write(json.dumps(file_info(Path(path))) + "\n")
    return Path(path)


def record(key: str, value) -> None:
    """Attach extra JSON-serializable info to the manifest under extra.<key> (e.g. wandb run id, LLM cache stats)."""
    d = run_dir()
    if d is None:
        return
    (d / "extra").mkdir(exist_ok=True)
    (d / "extra" / f"{key}.json").write_text(json.dumps(value, indent=1, default=str))


def artifact(path: str | Path) -> Path:
    """Declare a large output kept outside the run dir (checkpoint dir, framework logs): recorded by path and size,
    not hashed or copied. Returns the path unchanged."""
    d = run_dir()
    if d is not None:
        with open(d / "artifacts.jsonl", "a") as f:
            f.write(json.dumps({"path": str(Path(path).resolve())}) + "\n")
    return Path(path)


def attempt() -> int:
    """1 on a fresh run; 2+ when slurm requeued the job (preemption) and the command should resume."""
    return int(os.environ.get(_env("RUN_ATTEMPT"), 1))


def wandb_init(**kwargs):
    """wandb.init() linked both ways to the current run: the run id, group and config `run.tags` go into wandb tags,
    the run's resolved config (config.yaml) and id into wandb config, the purpose into notes; the wandb id/url go into
    the manifest (extra.wandb). On a requeued attempt it resumes the same wandb run.
    Project: $WANDB_PROJECT, else provenance.yaml's wandb_project."""
    import wandb
    kwargs.setdefault("project", os.environ.get("WANDB_PROJECT") or WANDB_PROJECT)
    rid = os.environ.get(_env("RUN_ID"))
    if rid:
        kwargs.setdefault("name", os.environ.get(_env("RUN_NAME")))
        kwargs.setdefault("group", os.environ.get(_env("RUN_GROUP")) or None)
        tags = list(kwargs.get("tags") or []) + [rid[:64]]
        group = os.environ.get(_env("RUN_GROUP"))
        if group:
            tags += [g[:64] for g in group.split("/")[:2]]
        tags += json.loads(os.environ.get(_env("RUN_TAGS")) or "[]")
        kwargs["tags"] = list(dict.fromkeys(tags))
        cfg_f = run_dir() / "config.yaml"
        resolved = {}
        if cfg_f.exists():
            import yaml
            resolved = yaml.safe_load(cfg_f.read_text()) or {}
        kwargs["config"] = {**resolved, **(kwargs.get("config") or {}), "xp_run_id": rid}
        kwargs.setdefault("notes", os.environ.get(_env("RUN_PURPOSE")))
        if not os.environ.get("WANDB_DIR") and run_dir() and "dir" not in kwargs:
            # wandb's local files go in the run dir (hidden, not pulled); in the cwd (the code tree) they make the
            # next `xp run` in that checkout refuse a dirty tree.
            (run_dir() / ".wandb").mkdir(parents=True, exist_ok=True)
            kwargs["dir"] = str(run_dir() / ".wandb")
        prev = run_dir() / "extra" / "wandb.json"
        if attempt() > 1 and prev.exists() and "id" not in kwargs:
            kwargs.update(id=json.loads(prev.read_text())["id"], resume="allow")
    run = wandb.init(**kwargs)
    record("wandb", {"id": run.id, "project": run.project, "entity": run.entity, "url": run.url, "name": run.name})
    return run
