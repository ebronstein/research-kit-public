"""`xp pull`: copy run dirs from a cluster checkout to this machine and register their manifests.

Clusters (ssh host and run-index dirs, globs allowed) come from provenance.yaml's `clusters:`.

Files above --max-size stay on the cluster; they're listed in data/runs/<id>/.pulled.json, and `xp check` doesn't
flag them as missing. Artifacts (checkpoints) are never copied; their manifest entries say where they live.
Re-pulling a run updates it (useful while it is still running).
"""
import json
import subprocess
from pathlib import Path
import sys
import time

from .manifest import MANIFESTS, RUNS, RUNS_ROOT, check_group, link, record_group, status
from .settings import CLUSTERS, hook

ALWAYS = ["manifest.json", "heartbeat", "git.diff", "packages.txt", "inputs.jsonl", "artifacts.jsonl",
          "untracked/***", "code/***", "extra/***"]


def _ssh(host: str, cmd: str) -> str:
    r = subprocess.run(["ssh", host, cmd], capture_output=True, text=True, timeout=120)
    if r.returncode not in (0, 1, 2):  # ls exits 2 when a glob matches nothing
        sys.exit(f"ssh {host} failed: {r.stderr.strip()}")
    return r.stdout


def remote_runs(cluster: str, runs_glob: list[str] | None = None) -> dict[str, str]:
    """run_id -> remote run dir, for every run dir with a manifest."""
    c = CLUSTERS[cluster]
    if isinstance(c.get("runs"), str):
        c = {**c, "runs": [c["runs"]]}
    globs = " ".join(f"{g}/*/manifest.json" for g in runs_glob or c["runs"])
    out = {}
    for line in _ssh(c["host"], f"ls -d {globs} 2>/dev/null").split():
        d = line.rsplit("/", 1)[0]
        out[d.rsplit("/", 1)[1]] = d
    return out


def _local_dir(rid: str, host: str, rdir: str) -> Path:
    """Where a pulled run goes here: its existing dir, else runs/<group>/<id> with the group from the remote manifest
    (or, for runs from before groups, from the adapter's suggest_group)."""
    idx = RUNS / rid
    if idx.exists():
        return idx
    suggest = hook("suggest_group")
    m = json.loads(_ssh(host, f"cat {rdir}/manifest.json") or "{}")
    group = m.get("group") or (suggest(m.get("name", ""), m.get("command", "")) if m else None) or "misc"
    d = RUNS_ROOT / check_group(group) / rid
    d.mkdir(parents=True, exist_ok=True)
    link(rid, d)
    if m and not m.get("group"):
        record_group(rid, group)  # a run from before groups: its group goes in <experiments>/run_groups.tsv
    return idx


def pull(cluster: str, ids: list[str], since_days: float | None, max_size: str, dry_run: bool,
         runs_glob: list[str] | None = None, missing: bool = False) -> None:
    host = CLUSTERS[cluster]["host"]
    found = remote_runs(cluster, runs_glob)
    if missing:
        sel = {r: d for r, d in found.items() if not (MANIFESTS / f"{r}.json").exists()}
    elif ids:
        sel = {r: d for r, d in found.items() if any(r.startswith(i) or i in r for i in ids)}
    elif since_days is not None:
        cutoff = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() - since_days * 86400))
        sel = {r: d for r, d in found.items() if r >= cutoff}
    else:
        sys.exit("give run ids (or substrings), --since DAYS, or --missing")
    if not sel:
        print(f"no matching runs on {cluster} ({len(found)} total)")
        return
    for rid, rdir in sorted(sel.items()):
        if dry_run:
            print(f"would pull {host}:{rdir}")
            continue
        local = _local_dir(rid, host, rdir)
        r = subprocess.run(["rsync", "-a", f"--max-size={max_size}", f"{host}:{rdir}/", f"{local}/"],
                           capture_output=True, text=True)
        if not r.returncode:  # provenance files always come over, whatever their size
            r = subprocess.run(["rsync", "-a", *[f"--include={x}" for x in ALWAYS], "--exclude=*",
                                f"{host}:{rdir}/", f"{local}/"], capture_output=True, text=True)
        if r.returncode:
            print(f"{rid}: rsync failed: {r.stderr.strip()[-300:]}")
            continue
        m = json.loads((local / "manifest.json").read_text())
        present = {str(f.relative_to(local)) for f in local.rglob("*") if f.is_file()}
        skipped = [o["path"] for o in m.get("outputs", []) if not o.get("external") and o["path"] not in present]
        info = {"from": f"{host}:{rdir}", "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "skipped": skipped}
        job = (m.get("attempts") or [{}])[-1].get("slurm_job_id")
        if m["status"] == "running" and job:  # killed without finalizing if slurm no longer knows the job
            info["slurm_job_gone"] = not _ssh(host, f"squeue -h -j {job} 2>/dev/null").strip()
        (local / ".pulled.json").write_text(json.dumps(info, indent=1))
        MANIFESTS.mkdir(parents=True, exist_ok=True)
        mf = MANIFESTS / f"{rid}.json"
        mf.write_text(json.dumps(m, indent=1) + "\n")
        n_att = len(m.get("attempts", [])) or 1
        print(f"{rid}: {status(m)}, {n_att} attempt(s), {len(m.get('outputs', []))} outputs"
              + (f" ({len(skipped)} left on {cluster}: > {max_size})" if skipped else "")
              + (f", {len(m.get('artifacts', []))} artifacts on {cluster}" if m.get("artifacts") else ""))
