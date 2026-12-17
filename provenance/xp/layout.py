"""Run-dir layout operations: `xp migrate`, `xp mv`, `xp release`, `xp import`.

Layout (on each machine, under its work root: the main checkout, or the cluster work dir; paths as configured
in provenance.yaml, defaults shown):
  runs/<group>/<run_id>/      run dirs, grouped (adapter's suggest_group); immutable
  data/runs/<run_id>          index: symlink to the run's dir. Older runs are real dirs here until migrated.
  data/<task>/<name>/         releases: curated datasets = symlinks to a run's files + dataset.yaml
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import yaml

from .manifest import EXPERIMENTS, RUN_ID_RE, RUNS, RUNS_ROOT, STALE_S, WORK, artifact_info, check_group, \
    file_info, group_map, heartbeat_age, link, load, record_group, rel
from .settings import PATHS, ROOT, hook, task_example

RELEASES = WORK / PATHS["releases"]
SKIP_FILES = {"moves.jsonl", "stdout.log", "heartbeat", "manifest.json", "packages.txt", "packages_command.txt", "inputs.jsonl",
              "artifacts.jsonl", "config.yaml", "args.jsonl", ".pulled.json", "git.diff"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _slurm_alive(m: dict) -> bool:
    job = (m.get("attempts") or [{}])[-1].get("slurm_job_id") or m.get("env", {}).get("slurm_job_id")
    if not job or not shutil.which("squeue"):
        return False
    r = subprocess.run(["squeue", "-h", "-j", str(job)], capture_output=True, text=True)
    return r.returncode == 0 and bool(r.stdout.strip())


def in_flight(run_id: str, m: dict | None) -> bool:
    """Still being written: a running manifest with a fresh heartbeat, or a live slurm job."""
    if m is None:
        age = heartbeat_age(run_id)
        return age is None or age < STALE_S * 6  # no manifest yet: only touch it once it has been quiet for an hour
    if m.get("status") != "running":
        return False
    age = heartbeat_age(run_id)
    return (age is not None and age < STALE_S * 6) or _slurm_alive(m)


def _set_group(run_id: str, d: Path, group: str, note: dict) -> None:
    """Record the move: in the run dir (moves.jsonl, bookkeeping) and in <experiments>/run_groups.tsv (committed).
    Manifests are historical and stay untouched."""
    with open(d / "moves.jsonl", "a") as f:
        f.write(json.dumps({**note, "group": group}) + "\n")
    record_group(run_id, group)


def move(run_id: str, group: str, dry_run: bool = False) -> str:
    """Put a run's dir at RUNS_ROOT/<group>/<run_id> and point the index at it. Works for legacy real dirs in the
    index (migration) and for already-grouped runs (regrouping)."""
    group = check_group(group)
    idx = RUNS / run_id
    if not idx.exists():
        raise FileNotFoundError(f"{run_id}: not on this machine")
    src = idx.resolve()
    dst = RUNS_ROOT / group / run_id
    if dst.exists() and src == dst.resolve():
        return f"{run_id}: already in {group}"
    if dst.exists():
        raise FileExistsError(f"{dst} exists")
    if dry_run:
        return f"would move {rel(src)} -> {rel(dst)}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))  # a rename on the same filesystem
    link(run_id, dst)
    old_parent = src.parent
    if old_parent != RUNS.resolve() and old_parent.is_relative_to(RUNS_ROOT.resolve()):
        try:  # prune now-empty group dirs
            while old_parent != RUNS_ROOT.resolve() and not any(old_parent.iterdir()):
                old_parent.rmdir()
                old_parent = old_parent.parent
        except OSError:
            pass
    _set_group(run_id, dst, group, {"from": rel(src), "to": rel(dst), "at": _now()})
    return f"moved {run_id} -> {group}"


def read_map(path: str | None) -> dict[str, str]:
    """run_id<TAB>group lines (# comments allowed): explicit groups that override the rules."""
    out = {}
    for line in Path(path).read_text().splitlines() if path else []:
        line = line.split("#", 1)[0].strip()
        if line:
            rid, group = line.split()[:2]
            out[rid] = group
    return out


def plan_migration(mapping: dict[str, str], exclude: list[str]) -> list[tuple[str, str | None, str]]:
    """(run_id, group or None, note) for every legacy real dir in the index."""
    suggest = hook("suggest_group")
    out = []
    if not RUNS.exists():
        return out
    for d in sorted(RUNS.iterdir()):
        rid = d.name
        if d.is_symlink() or not d.is_dir() or rid.startswith(".") or not RUN_ID_RE.match(rid):
            continue
        mp = d / "manifest.json"
        m = json.loads(mp.read_text()) if mp.exists() else load(rid)
        if any(x in rid for x in exclude):
            out.append((rid, None, "excluded"))
        elif in_flight(rid, m):
            out.append((rid, None, "in flight"))
        else:
            g = mapping.get(rid) or ((m or {}).get("group")) or group_map().get(rid) or \
                (suggest(m["name"], m["command"]) if m else None) or "misc"
            out.append((rid, g, "map" if rid in mapping else "rules"))
    return out


def migrate(map_path: str | None, exclude: list[str], apply: bool, plan_out: str | None) -> None:
    plan = plan_migration(read_map(map_path), exclude)
    if plan_out:
        Path(plan_out).write_text("".join(f"{r}\t{g or '-'}\t{n}\n" for r, g, n in plan))
    by_group: dict[str, int] = {}
    for rid, g, note in plan:
        if g is None:
            print(f"skip {rid} ({note})")
        else:
            by_group[g] = by_group.get(g, 0) + 1
    for g, n in sorted(by_group.items()):
        print(f"{n:4} {g}")
    print(f"{sum(by_group.values())} to move, {sum(1 for _, g, _ in plan if g is None)} skipped"
          + ("" if apply else "  (dry run; pass --apply)"))
    if apply:
        for rid, g, _ in plan:
            if g:
                print(move(rid, g))


def swap_index(force: bool) -> None:
    """Turn the index dir data/runs into a symlink to runs/_by_id (one-time, after migration). Real dirs still in the
    index (runs in flight) move with it, and their old paths keep resolving."""
    phys = RUNS.resolve()
    target = RUNS_ROOT / "_by_id"
    if RUNS.is_symlink():
        print(f"already swapped: {RUNS} -> {phys}")
        return
    left = [d.name for d in phys.iterdir() if d.is_dir() and not d.is_symlink()]
    if left and not force:
        raise SystemExit(f"{len(left)} real run dirs still in {phys} (e.g. {left[:3]}); migrate them or pass --force")
    if target.exists():
        raise SystemExit(f"{target} exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(phys, target)
    os.symlink(target, phys)
    print(f"{phys} -> {target}")


DATASETS = EXPERIMENTS / "datasets"  # committed release cards


def card_path(name: str) -> Path:
    return DATASETS / f"{name}.yaml"


def release(run_id: str, name: str, files: list[str], links: list[str], note: str) -> Path:
    """Publish a run's files as the dataset <task>/<name>: a committed card experiments/datasets/<task>/<name>.yaml
    (source run, file hashes, links to large artifacts kept elsewhere) and, on this machine, data/<task>/<name>/ with
    symlinks to the run's files through the index (regrouping the run never breaks them). Immutable: a new build is a
    new name."""
    check_group(name)
    if "/" not in name:
        raise SystemExit(f"release name is <task>/<name>, e.g. {task_example('dataset-v1')}")
    if card_path(name).exists() or (RELEASES / name).exists():
        raise SystemExit(f"{name} exists; releases are immutable (pick a new name)")
    run_dir = RUNS / run_id
    m = load(run_id)
    if m is None or not run_dir.exists():
        raise SystemExit(f"{run_id}: no manifest or run dir on this machine")
    if m.get("status") != "ok":
        raise SystemExit(f"{run_id}: status {m.get('status')}; release only ok runs")
    chosen = files or sorted(f.name for f in run_dir.iterdir() if f.name not in SKIP_FILES and
                             f.name not in ("extra", "code", "untracked") and not f.name.startswith("."))
    card = {"name": name, "description": note, "source_run": run_id, "source_purpose": m.get("purpose"),
            "source_commit": m["git"]["commit"], "created": _now(), "files": {}, "links": {}}
    for f in chosen:
        src = run_dir / f
        if not src.exists():
            raise SystemExit(f"{run_id}: no {f}")
        info = file_info(src)
        card["files"][f] = {k: info[k] for k in ("sha256", "bytes", "n_files", "fingerprint") if k in info}
    for item in links:
        lname, path = item.split("=", 1)
        card["links"][lname] = {"host_path": hook("perm_path")(str(Path(path).resolve())), **artifact_info(Path(path))}
    card_path(name).parent.mkdir(parents=True, exist_ok=True)
    card_path(name).write_text(yaml.safe_dump(card, sort_keys=False))
    d = materialize(name)
    print(f"released {run_id} as {rel(d)} ({len(card['files'])} files, {len(card['links'])} links); "
          f"card {card_path(name).relative_to(ROOT)} (commit it)")
    return d


def materialize(name: str | None = None) -> Path | None:
    """(Re)create data/<task>/<name>/ from committed cards on this machine: symlinks to the source run's files via
    the index (dangling if the run isn't here), links whose host_path exists here, and a copy of the card."""
    last = None
    for cf in [card_path(name)] if name else sorted(DATASETS.glob("*/*.yaml")):
        card = yaml.safe_load(cf.read_text())
        d = RELEASES / card["name"]
        d.mkdir(parents=True, exist_ok=True)
        for f in card.get("files") or {}:
            if not (d / f).is_symlink():
                os.symlink(WORK / PATHS["runs"] / card["source_run"] / f, d / f)
        for lname, info in (card.get("links") or {}).items():
            if not (d / lname).is_symlink() and Path(info["host_path"]).exists():
                os.symlink(info["host_path"], d / lname)
        (d / "dataset.yaml").write_text(cf.read_text())
        last = d
    return last


def check_releases() -> list[str]:
    """Problems with committed releases whose files are on this machine (changed content)."""
    problems = []
    for cf in sorted(DATASETS.glob("*/*.yaml")):
        card = yaml.safe_load(cf.read_text())
        run_dir = RUNS / card["source_run"]
        for f, info in (card.get("files") or {}).items():
            p = run_dir / f
            if p.exists() and info.get("sha256") and p.stat().st_size <= 2 * 1024**3 \
                    and file_info(p).get("sha256") != info["sha256"]:
                problems.append(f"{card['name']}/{f}: content differs from the release card")
    return problems
