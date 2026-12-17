"""kit-storage: project-agnostic checkpoint registry + reviewed pruning (see storage/README.md).

The engine and the cluster agent are shared; each project says where its checkpoints are and how they are laid out in
`storage.yaml`, and optionally adds an adapter (`unit_meta`, `pins`) for what only it knows (which run owns a dir,
whether it finished, what its docs cite).

    kit-storage scan [--cluster C] [--full]       crawl (incremental) and update the index
    kit-storage du [--by cluster,group,pinned]     GB summary
    kit-storage ls [--cluster C] [--min-gb N] [--unpinned] [--archived]
    kit-storage show <unit id or path substring>
    kit-storage pins                               pins and the reasons
    kit-storage plan [--cluster C] [--unit ID ...] [--keep-steps all|last_cited_best] [--grace-days N]
    kit-storage plan --release ID ... --cluster C [--keep-step ID:STEP ...]     OVERRIDE (the user's OK each time)
    kit-storage prune <plan.json> [-v]             dry run on the cluster (guards + file list)
    kit-storage prune <plan.json> --apply          asks you to type 'delete'; appends to prune_log.csv
    kit-storage ttl [--cluster C] [--days N]         TTL units: per-step expiry; warns on pinned/cited ones
    kit-storage promote <unit id> --cluster C [--apply]   copy a TTL unit to permanent space (needs pins.promote)
    kit-storage demote <id or path> ... --cluster C [--apply]   move a permanent unit/dir to TTL (needs pins.demote)
    kit-storage archive <id or path> ... --cluster C [--apply] [--wait S]   tar to archive space, stub, delete
                                                   (needs pins.archive; runs detached on the cluster)
    kit-storage archive [<id or path> ...] --cluster C --status       job states; logs finished ones
    kit-storage restore <id or path> ... --cluster C [--apply]         untar an archived dir back in place
    kit-storage quota [--cluster C]
    kit-storage sinks <cluster> [--read]           detached du of non-registry space (caches, logs, extra dirs)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import fcntl
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import yaml

KIT_STORAGE = Path(__file__).resolve().parent
AGENT_SRC = KIT_STORAGE / "agent.py"
RESULT_MARKER = "@@KIT_STORAGE_RESULT@@"
CONFIG_NAME = "storage.yaml"
GB = 1024 ** 3

DEFAULT_POLICY = {
    "grace_days": 7,              # untouched until idle this long (and not running)
    "prune_ttl": False,           # TTL storage expires on its own and frees no quota
    "drop_old_resume": True,      # resume-only files of every resumable step except the newest
    "drop_latest_resume_when_complete": True,  # ... and of the newest once the run is verified complete
    "drop_partial": True,         # resume files of aborted saves
    # Steps to keep whole: "last_cited_best" = newest loadable + cited/referenced + best-eval (+ the resume point
    # while it is needed); "all" = never delete a step.
    "keep_steps": "last_cited_best",
    "ephemeral_groups": [],       # unit groups deleted outright after the grace period
}


class TransportError(RuntimeError):
    pass


# ------------------------------------------------------------------ config


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True).stdout.strip()


@dataclass
class Ctx:
    repo: Path            # checkout holding storage.yaml (the current worktree)
    main: Path            # main checkout (shared state lives there)
    cfg: dict
    state: Path

    @property
    def policy(self) -> dict:
        return {**DEFAULT_POLICY, **(self.cfg.get("policy") or {})}


def load_ctx(start: Path | None = None, config: str | None = None) -> Ctx:
    start = (start or Path.cwd()).resolve()
    if config:
        cfg_path = Path(config).resolve()
        repo = cfg_path.parent
    else:
        top = _git(start, "rev-parse", "--show-toplevel")
        repo = Path(top) if top else start
        cfg_path = repo / CONFIG_NAME
    if not cfg_path.exists():
        raise SystemExit(f"no {CONFIG_NAME} in {repo} (see ~/research-kit/storage/README.md)")
    cfg = yaml.safe_load(cfg_path.read_text()) or {}
    common = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = Path(common).parent if common else repo
    state = Path(os.environ.get("KIT_STORAGE_STATE") or main / cfg.get("state_dir", ".storage"))
    state.mkdir(parents=True, exist_ok=True)
    for spec in cfg.get("units") or []:
        if spec.get("layout") not in (cfg.get("layouts") or {}):
            raise SystemExit(f"unit {spec.get('glob')}: unknown layout {spec.get('layout')!r}")
    return Ctx(repo=repo, main=main, cfg=cfg, state=state)


def clusters(ctx: Ctx) -> dict:
    return ctx.cfg.get("clusters") or {}


def unit_specs(ctx: Ctx, cluster: str) -> list[dict]:
    return [u for u in ctx.cfg.get("units") or [] if u.get("cluster") == cluster]


def unit_id(path: str, spec: dict) -> str:
    rx = spec.get("id_re")
    if rx:
        m = re.search(rx, path)
        if m:
            return m.group(1)
    return os.path.basename(path.rstrip("/"))


# ------------------------------------------------------------------ transport


def build_program(params: dict) -> str:
    return AGENT_SRC.read_text() + "\n\nmain(json.loads(%r))\n" % json.dumps(params)


def _parse(stdout: str, stderr: str, rc: int, where: str) -> dict:
    if RESULT_MARKER not in stdout:
        raise TransportError(f"[{where}] agent produced no result (rc={rc}):\n{(stderr or stdout).strip()[-2000:]}")
    return json.loads(stdout.split(RESULT_MARKER, 1)[1].strip().splitlines()[0])


def run_agent(ctx: Ctx, cluster: str, params: dict, timeout: int = 3600, host: str | None = None) -> dict:
    c = clusters(ctx)[cluster]
    prog = build_program(params)
    if c.get("transport", "ssh") == "local":
        cmd = [c.get("python") or sys.executable, "-"]
    else:
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=60", host or c["host"],
               f"{c.get('python', 'python3')} -"]
    try:
        p = subprocess.run(cmd, input=prog, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise TransportError(f"[{cluster}] agent timed out after {timeout}s") from e
    return _parse(p.stdout, p.stderr, p.returncode, cluster)


def run_shell(ctx: Ctx, cluster: str, cmd: str, timeout: int = 120) -> subprocess.CompletedProcess:
    c = clusters(ctx)[cluster]
    argv = ["bash", "-c", cmd] if c.get("transport", "ssh") == "local" else \
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=60", c["host"], cmd]
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


def agent_params(ctx: Ctx, cluster: str, op: str, **kw) -> dict:
    c = clusters(ctx)[cluster]
    return {"op": op, "units": unit_specs(ctx, cluster), "layouts": ctx.cfg.get("layouts") or {},
            "ttl_prefixes": c.get("ttl_prefixes") or [], "demote_globs": c.get("demote_globs") or [], **kw}


# ------------------------------------------------------------------ index


class Lock:
    def __init__(self, ctx: Ctx):
        self.path = ctx.state / ".lock"

    def __enter__(self):
        self.f = open(self.path, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def load_index(ctx: Ctx) -> dict:
    p = ctx.state / "index.json"
    return json.loads(p.read_text()) if p.exists() else {"clusters": {}, "units": {}}


def save_index(ctx: Ctx, idx: dict) -> None:
    p = ctx.state / "index.json"
    tmp = p.with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(idx, indent=1, sort_keys=True))
    os.replace(tmp, p)


def key(cluster: str, path: str) -> str:
    return f"{cluster}:{path}"


def scan(ctx: Ctx, cluster: str, full: bool = False) -> dict:
    with Lock(ctx):
        idx = load_index(ctx)
        known = {u["path"]: u.get("fingerprint") for k, u in idx["units"].items()
                 if u["cluster"] == cluster and u.get("status") == "present"}
        res = run_agent(ctx, cluster, agent_params(ctx, cluster, "scan", known=known, full=full))
        specs = {s["glob"]: s for s in unit_specs(ctx, cluster)}
        seen = set()
        for r in res["records"]:
            k = key(cluster, r["path"])
            seen.add(k)
            old = idx["units"].get(k, {})
            if r.get("unchanged"):
                old.update(status="present", mtime=r.get("mtime", old.get("mtime")))
                idx["units"][k] = old
                continue
            spec = specs.get(r.get("unit_glob")) or {}
            if r.get("status") == "archived":   # `archive` left a stub where the dir was
                idx["units"][k] = {**old, "path": r["path"], "cluster": cluster, "status": "archived",
                                   "id": old.get("id") or unit_id(r["path"], spec),
                                   "group": old.get("group") or spec.get("group", ""), "layout": r.get("layout"),
                                   "unit_glob": r.get("unit_glob"), "archive": r.get("archive") or {},
                                   "scanned_at": time.time()}
                continue
            r.pop("unchanged", None)
            r.update(cluster=cluster, id=unit_id(r["path"], spec) if spec else old.get("id", r["path"]),
                     group=spec.get("group") or old.get("group") or r.get("layout", ""),
                     scanned_at=time.time())
            if r.get("status") == "gone":
                r = {**old, "status": "gone", "scanned_at": time.time()}
            idx["units"][k] = r
        # units of this cluster whose glob no longer matches anything they were found by
        for k, u in idx["units"].items():
            if u["cluster"] == cluster and k not in seen and u.get("status") == "present":
                u["status"] = "unlisted"
        # gone without a stub (scratch purge removed it?) but archive_log.csv says where it went
        archived = archived_paths(ctx, cluster)
        for k, u in idx["units"].items():
            if u["cluster"] == cluster and u.get("status") in ("gone", "unlisted") and u["path"] in archived:
                u.update(status="archived", archive=archived[u["path"]])
        idx["clusters"][cluster] = {"scanned_at": time.time(), "host": res.get("host"), "errors": res["errors"],
                                    "seconds": res["seconds"]}
        save_index(ctx, idx)
    return res


# ------------------------------------------------------------------ adapter, meta, pins


def load_adapter(ctx: Ctx):
    rel = ctx.cfg.get("adapter")
    if not rel:
        return None
    path = ctx.repo / rel
    sys.path.insert(0, str(ctx.repo))
    spec = importlib.util.spec_from_file_location("kit_storage_adapter", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def present_units(idx: dict) -> dict[str, dict]:
    return {k: u for k, u in idx["units"].items() if u.get("status") == "present"}


def unit_meta(ctx: Ctx, units: dict[str, dict], adapter) -> dict[str, dict]:
    """Per unit: run_id, state (running/finished/failed/unknown), complete (True only if verified), best_eval_step,
    tags, purpose. Defaults come from the unit's ckpt_manifest.json; the adapter overrides."""
    out = {}
    pins = ctx.cfg.get("pins") or {}
    resumable = set(pins.get("resumable") or [])
    no_resume = set(pins.get("no_resume") or [])
    for k, u in units.items():
        m = u.get("manifest") or {}
        tags = (["resumable"] if u["id"] in resumable or m.get("resumable") else []) + \
               (["no-resume"] if u["id"] in no_resume else [])
        out[k] = {"run_id": m.get("run_id", ""), "state": "unknown",
                  "complete": True if m.get("training_complete") else None,
                  "best_eval_step": m.get("best_eval_step"), "tags": tags, "purpose": ""}
    if adapter is not None and hasattr(adapter, "unit_meta"):
        for k, extra in (adapter.unit_meta(units, ctx) or {}).items():
            if k in out:
                tags = sorted(set(out[k]["tags"]) | set(extra.pop("tags", []) or []))
                out[k].update({kk: v for kk, v in extra.items() if v is not None}, tags=tags)
    return out


@dataclass
class Pins:
    hard: dict[str, list[str]] = field(default_factory=dict)   # unit id -> why; unit + every step kept
    soft: dict[str, list[str]] = field(default_factory=dict)   # unit kept, ref steps kept, other steps per policy
    ref_steps: dict[str, set[int]] = field(default_factory=dict)

    def kind(self, uid: str) -> str:
        return "hard" if uid in self.hard else "soft" if uid in self.soft else ""

    def of(self, uid: str) -> list[str]:
        return self.hard.get(uid, []) + self.soft.get(uid, [])

    def merge(self, other: dict) -> None:
        for name in ("hard", "soft"):
            for uid, why in (other.get(name) or {}).items():
                getattr(self, name).setdefault(uid, []).extend([why] if isinstance(why, str) else why)
        for uid, steps in (other.get("ref_steps") or {}).items():
            self.ref_steps.setdefault(uid, set()).update(int(s) for s in steps)

    def to_json(self) -> dict:
        return {"hard": self.hard, "soft": self.soft, "ref_steps": {k: sorted(v) for k, v in self.ref_steps.items()}}


STEP_REF = r"[^\s'\"`)]*?(?:global_step|checkpoint|step)[_-]?0*(\d+)(?!\d)"


def scan_repo_refs(repo: Path, globs: list[str], ids: set[str], exclude: list[str]) -> dict[str, dict]:
    """unit id -> {"files": files naming it, "steps": steps named right after it (…/<id>/step_0004000)}."""
    if not ids or not globs:
        return {}
    pat = re.compile(r"(?<![A-Za-z0-9_.-])(" + "|".join(sorted(map(re.escape, ids), key=len, reverse=True))
                     + r")(?![A-Za-z0-9_.])")
    files, steps, seen = defaultdict(set), defaultdict(set), set()
    for g in globs:
        for p in repo.glob(g):
            if p in seen or not p.is_file():
                continue
            seen.add(p)
            rel = str(p.relative_to(repo))
            if any(re.search(x, rel) for x in exclude):
                continue
            try:
                text = p.read_text(errors="replace")
            except OSError:
                continue
            for m in pat.finditer(text):
                uid = m.group(1)
                files[uid].add(rel)
                sm = re.match(STEP_REF, text[m.end():m.end() + 120])
                if sm and "\n" not in text[m.end():m.end() + sm.end()]:
                    steps[uid].add(int(sm.group(1)))
    return {k: {"files": sorted(v), "steps": steps.get(k, set())} for k, v in files.items()}


def compute_pins(ctx: Ctx, units: dict[str, dict], adapter) -> Pins:
    pins = Pins()
    pc = ctx.cfg.get("pins") or {}
    for uid, why in (pc.get("keep") or {}).items():
        pins.hard.setdefault(uid, []).append(f"storage.yaml keep: {why}")
    for uid, why in (pc.get("promote") or {}).items():   # decided to keep: copied out of TTL by `promote`
        pins.soft.setdefault(uid, []).append(f"storage.yaml promote: {why}")
    ids = {u["id"] for u in units.values()}
    for uid, ref in scan_repo_refs(ctx.repo, pc.get("ref_globs") or [], ids, pc.get("ref_exclude") or []).items():
        fs = ref["files"]
        pins.soft.setdefault(uid, []).append("referenced by " + ", ".join(fs[:2]) + (f" (+{len(fs) - 2})" if len(fs) > 2 else ""))
        pins.ref_steps.setdefault(uid, set()).update(ref["steps"])
    if adapter is not None and hasattr(adapter, "pins"):
        pins.merge(adapter.pins(units, ctx) or {})
    return pins


# ------------------------------------------------------------------ plan


def _gb(b) -> float:
    return round((b or 0) / GB, 3)


def _size(b) -> str:
    b = float(b or 0)
    return f"{b / GB:.2f} GB" if b >= GB / 10 else f"{b / 1024 ** 2:.1f} MB"


def plan_unit(u: dict, meta: dict, pins: Pins, pol: dict, now: float) -> tuple[list[dict], str]:
    """Actions for one present unit, and a one-word status when there are none."""
    uid = u["id"]
    if u.get("storage") == "ttl" and not pol.get("prune_ttl"):
        return [], "ttl"
    if meta.get("state") == "running":
        return [], "running"
    if meta.get("in_use"):
        return [], "in-use"
    idle = max(float(u.get("mtime") or 0), float(meta.get("last_activity") or 0))
    if now - idle < float(pol["grace_days"]) * 86400:
        return [], "in-grace"
    hard = pins.kind(uid) == "hard"
    pinned = pins.kind(uid) != ""
    ref = pins.ref_steps.get(uid, set())
    base = {"cluster": u["cluster"], "unit": u["path"], "unit_id": uid, "fingerprint": u.get("fingerprint", ""),
            "group": u.get("group", "")}
    if u.get("group") in set(pol.get("ephemeral_groups") or []) and not pinned:
        return [dict(base, action="delete_unit", path=u["path"], step="", gb=_gb(u.get("bytes_total")),
                     reason=f"group {u.get('group')} is ephemeral")], ""
    steps = {int(s): v for s, v in (u.get("steps") or {}).items()}
    resumable = sorted(s for s, v in steps.items() if v.get("resumable"))
    partial = sorted(s for s, v in steps.items() if v.get("partial"))
    latest = max(resumable) if resumable else None
    complete = meta.get("complete") is True
    tags = set(meta.get("tags") or [])
    # The training-time checkpoint policy (ckpt_manifest.json `checkpoints`) prunes the steps it owns itself, so the
    # planner never deletes an owned step and mirrors its keep_train_state for their resume files: "all" never
    # strips; "last" keeps the newest one's even after training_complete (a finished run can be continued; the
    # trainer already stripped the rest); "none" strips them all once training_complete. Steps it protects
    # (save_steps, keep_steps, final) are kept like cited ones. Steps it does not own (older saves, copies) are the
    # planner's to decide.
    man = u.get("manifest") or {}
    cks = {int(k): v for k, v in (man.get("checkpoints") or {}).items()}
    owned = {s for s, c in cks.items() if c.get("owned")}
    protected = {s for s, c in cks.items() if c.get("protected")}
    kts = (man.get("policy") or {}).get("keep_train_state") or "last"
    newest_owned = max(owned) if owned else None

    def owned_strippable(s):
        if kts == "all":
            return False
        if kts == "none":   # as "last" while training, then the newest one too
            return s != newest_owned or bool(man.get("training_complete"))
        return s != newest_owned   # "last"
    actions = []
    if "resumable" not in tags:
        for s in resumable:
            if not steps[s].get("loadable") or not steps[s]["bytes"].get("resume"):
                continue  # resume files are this step's only copy of the model
            if s in owned and not owned_strippable(s) and "no-resume" not in tags:
                continue  # the training policy keeps this one's resume state on purpose (no_resume overrides)
            extra = {}
            if s != latest and pol["drop_old_resume"]:
                reason = f"older than the resume point {latest}"
            elif s == latest and pol["drop_latest_resume_when_complete"] and complete:
                reason, extra = "run verified complete: nothing to resume", {"drops_resume_point": True}
            elif s == latest and "no-resume" in tags:   # the user's explicit OK: independent of the policy flag
                reason, extra = "tagged no-resume", {"drops_resume_point": True}
            else:
                continue
            actions.append(dict(base, action="drop_resume", step=s, path=f"{u['path']}#step{s}",
                                gb=_gb(steps[s]["bytes"]["resume"]), reason=reason, **extra))
    if pol["drop_partial"]:
        for s in partial:
            actions.append(dict(base, action="drop_partial", step=s, path=f"{u['path']}#step{s}",
                                gb=_gb(steps[s]["bytes"].get("resume")),
                                reason="partial checkpoint (aborted save): never resumable"))
    if pol["keep_steps"] == "last_cited_best" and not hard:
        loadable = sorted(s for s, v in steps.items() if v.get("loadable"))
        keep = set(ref) | protected | owned
        if loadable:
            keep.add(max(loadable))
        best = meta.get("best_eval_step")
        if str(best).lstrip("-").isdigit():
            keep.add(int(best))
        dropping = {a["step"] for a in actions if a.get("drops_resume_point") or a["action"] == "drop_resume"}
        if latest is not None and latest not in dropping:
            keep.add(latest)  # still the resume point
        for s in sorted(steps):
            if s in keep:
                continue
            actions = [a for a in actions if a["step"] != s]
            why = "not newest/cited/best-eval"
            actions.append(dict(base, action="delete_step", step=s, path=f"{u['path']}#step{s}",
                                gb=_gb(steps[s].get("total")), reason=why,
                                **({"drops_resume_point": True} if s == latest else {})))
    order = {"delete_unit": 0, "delete_step": 1, "drop_partial": 2, "drop_resume": 3}
    actions.sort(key=lambda a: (order[a["action"]], a["step"] if a["step"] != "" else -1))
    for a in actions:
        if complete or "no-resume" in tags:
            a["drops_resume_point"] = True  # nothing to resume: earlier steps may become the "newest" mid-prune
        if hard:
            a["reason"] += " (unit pinned: every step stays)"
        elif pinned:
            a["reason"] += " (unit referenced; referenced steps kept)"
    return actions, "" if actions else ("pinned" if hard else "referenced" if pinned else "nothing-to-prune")


def make_plan(ctx: Ctx, cluster_filter: set[str] | None = None, unit_filter: set[str] | None = None,
              overrides: dict | None = None) -> dict:
    pol = {**ctx.policy, **(overrides or {})}
    idx = load_index(ctx)
    units = present_units(idx)
    adapter = load_adapter(ctx)
    meta = unit_meta(ctx, units, adapter)
    pins = compute_pins(ctx, units, adapter)
    now = time.time()
    actions, status_gb, status_n = [], defaultdict(float), defaultdict(int)
    for k, u in sorted(units.items()):
        if cluster_filter and u["cluster"] not in cluster_filter:
            continue
        if unit_filter and u["id"] not in unit_filter:
            continue
        acts, status = plan_unit(u, meta[k], pins, pol, now)
        actions.extend(acts)
        if status:
            status_gb[status] += _gb(u.get("bytes_total"))
            status_n[status] += 1
    return _finish_plan(ctx, actions, pol, {s: {"units": status_n[s], "gb": round(g, 1)} for s, g in status_gb.items()})


def plan_release(ctx: Ctx, cluster: str, ids: set[str], keep_steps: dict[str, set[int]],
                 include_hard: bool = False) -> dict:
    """OVERRIDE: delete named units (or every step but --keep-step ones) in spite of soft pins. The user's OK each time."""
    idx = load_index(ctx)
    units = present_units(idx)
    adapter = load_adapter(ctx)
    meta = unit_meta(ctx, units, adapter)
    pins = compute_pins(ctx, units, adapter)
    actions, refused = [], {}
    for uid in sorted(ids):
        here = [(k, u) for k, u in units.items() if u["id"] == uid and u["cluster"] == cluster]
        if not here:
            refused[uid] = f"no present unit on {cluster}"
            continue
        for k, u in here:
            if meta[k].get("state") == "running" or meta[k].get("in_use"):
                refused[uid] = "running or in use"
                continue
            if pins.kind(uid) == "hard" and not include_hard:
                refused[uid] = "hard-pinned: " + "; ".join(pins.hard[uid])
                continue
            base = {"cluster": cluster, "unit": u["path"], "unit_id": uid, "fingerprint": u.get("fingerprint", ""),
                    "group": u.get("group", "")}
            keep = keep_steps.get(uid)
            if keep is None:
                actions.append(dict(base, action="delete_unit", path=u["path"], step="", gb=_gb(u.get("bytes_total")),
                                    reason="released [OVERRIDE --release]"))
                continue
            steps = {int(s): v for s, v in (u.get("steps") or {}).items()}
            missing = sorted(s for s in keep if not steps.get(s, {}).get("loadable"))
            if missing:
                refused[uid] = f"kept steps {missing} are not loadable in {u['path']}"
                continue
            for s in sorted(set(steps) - keep):
                actions.append(dict(base, action="delete_step", step=s, path=f"{u['path']}#step{s}",
                                    gb=_gb(steps[s].get("total")), drops_resume_point=True,
                                    reason=f"released: keeping only steps {sorted(keep)} [OVERRIDE --release]"))
    plan = _finish_plan(ctx, actions, ctx.policy, {})
    plan["refused"] = refused
    plan["override"] = "release"
    return plan


def _finish_plan(ctx: Ctx, actions: list[dict], pol: dict, untouched: dict) -> dict:
    for i, a in enumerate(actions):
        a["id"] = i
        if a["action"] in ("delete_step", "drop_resume", "drop_partial"):
            a["path"] = a["path"].split("#step")[0]  # the agent resolves the step dir itself
    return {"created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "project": ctx.cfg.get("project", ctx.main.name), "policy": pol, "actions": actions,
            "untouched": untouched, "layouts": ctx.cfg.get("layouts") or {},
            "units_cfg": ctx.cfg.get("units") or [], "clusters_cfg": clusters(ctx)}


def save_plan(ctx: Ctx, plan: dict) -> Path:
    d = ctx.state / "plans"
    d.mkdir(exist_ok=True)
    p = d / f"plan-{time.strftime('%Y%m%d-%H%M%S')}.json"
    p.write_text(json.dumps(plan, indent=1))
    return p


def print_plan(plan: dict) -> None:
    by = defaultdict(lambda: [0, 0.0])
    for a in plan["actions"]:
        by[(a["cluster"], a["action"])][0] += 1
        by[(a["cluster"], a["action"])][1] += a.get("gb") or 0
    for (c, act), (n, g) in sorted(by.items()):
        print(f"{c:8} {act:14} {n:5}  {g:9.1f} GB")
    print(f"total {sum(a.get('gb') or 0 for a in plan['actions']):.1f} GB in {len(plan['actions'])} actions")
    for s, v in sorted(plan.get("untouched", {}).items()):
        print(f"untouched {s:16} {v['units']:4} units {v['gb']:9.1f} GB")
    for uid, why in (plan.get("refused") or {}).items():
        print(f"REFUSED {uid}: {why}")


# ------------------------------------------------------------------ prune


def prune(ctx: Ctx, plan_path: Path, apply: bool, verbose: bool) -> int:
    plan = json.loads(plan_path.read_text())
    by_cluster = defaultdict(list)
    for a in plan["actions"]:
        by_cluster[a["cluster"]].append(a)
    if apply:
        gb = sum(a.get("gb") or 0 for a in plan["actions"])
        print(f"{len(plan['actions'])} actions, {gb:.1f} GB on {sorted(by_cluster)}. Type 'delete' to apply:")
        if sys.stdin.readline().strip() != "delete":
            print("aborted")
            return 1
    bad = 0
    log = ctx.state / "prune_log.csv"
    for cluster, acts in sorted(by_cluster.items()):
        c = plan["clusters_cfg"][cluster]
        params = {"op": "prune", "apply": apply, "actions": acts, "layouts": plan["layouts"],
                  "units": [u for u in plan["units_cfg"] if u.get("cluster") == cluster],
                  "ttl_prefixes": c.get("ttl_prefixes") or []}
        res = run_agent(ctx, cluster, params)
        by_id = {a["id"]: a for a in acts}
        freed = 0
        for r in res["results"]:
            a = by_id[r["id"]]
            if not r.get("ok"):
                bad += 1
                print(f"REFUSED {cluster} {a['unit_id']} {a['action']} step={a['step']}: {r.get('error')}")
                continue
            freed += r.get("bytes") or 0
            if verbose or apply:
                print(f"{'deleted' if apply else 'would delete'} {cluster} {a['unit_id']} {a['action']} "
                      f"step={a['step']} {_gb(r.get('bytes')):.2f} GB" + ("" if not verbose else
                      "\n    " + "\n    ".join(r.get("paths") or [])))
            if apply:
                new = not log.exists()
                with open(log, "a", newline="") as f:
                    w = csv.writer(f)
                    if new:
                        w.writerow(["at", "cluster", "unit_id", "unit", "action", "step", "bytes", "reason", "plan"])
                    w.writerow([time.strftime("%Y-%m-%dT%H:%M:%S%z"), cluster, a["unit_id"], a["unit"], a["action"],
                                a["step"], r.get("bytes"), a["reason"], plan_path.name])
        print(f"{cluster}: {'freed' if apply else 'would free'} {freed / GB:.1f} GB "
              f"({sum(1 for r in res['results'] if r.get('ok'))} ok, "
              f"{sum(1 for r in res['results'] if not r.get('ok'))} refused)")
        if apply:
            scan(ctx, cluster)
    return 1 if bad else 0


# ------------------------------------------------------------------ reports


def _rows(ctx: Ctx):
    idx = load_index(ctx)
    units = present_units(idx)
    adapter = load_adapter(ctx)
    meta = unit_meta(ctx, units, adapter)
    pins = compute_pins(ctx, units, adapter)
    return idx, units, meta, pins


def cmd_du(ctx: Ctx, by: list[str]) -> None:
    _, units, meta, pins = _rows(ctx)
    agg = defaultdict(lambda: defaultdict(float))
    for k, u in units.items():
        keyv = tuple({"cluster": u["cluster"], "group": u.get("group", ""), "layout": u.get("layout", ""),
                      "pinned": pins.kind(u["id"]) or "-", "storage": u.get("storage", "")}[b] for b in by)
        steps = (u.get("steps") or {}).values()
        agg[keyv]["total"] += u.get("bytes_total") or 0
        for r in ("weights", "resume", "other"):
            agg[keyv][r] += sum(s["bytes"].get(r, 0) for s in steps)
        agg[keyv]["n"] += 1
    print(" ".join(f"{b:>14}" for b in by) + f"{'units':>7}{'total':>9}{'weights':>9}{'resume':>9}{'other':>9}  (GB)")
    for kv, v in sorted(agg.items(), key=lambda x: -x[1]["total"]):
        print(" ".join(f"{str(x):>14}" for x in kv) + f"{int(v['n']):7}{v['total'] / GB:9.1f}{v['weights'] / GB:9.1f}"
              f"{v['resume'] / GB:9.1f}{v['other'] / GB:9.1f}")


def cmd_ls(ctx: Ctx, cluster: str | None, min_gb: float, unpinned: bool, archived: bool = False) -> None:
    if archived:
        return cmd_ls_archived(ctx, cluster)
    _, units, meta, pins = _rows(ctx)
    print(f"{'cluster':8} {'id':40} {'group':18} {'GB':>8} {'steps':>5} {'resume':>7} {'pin':5} {'done':5} path")
    for k, u in sorted(units.items(), key=lambda x: -(x[1].get("bytes_total") or 0)):
        if (cluster and u["cluster"] != cluster) or _gb(u.get("bytes_total")) < min_gb:
            continue
        if unpinned and pins.kind(u["id"]):
            continue
        steps = u.get("steps") or {}
        print(f"{u['cluster']:8} {u['id'][:40]:40} {u.get('group', '')[:18]:18} {_gb(u.get('bytes_total')):8.1f} "
              f"{len(steps):5} {sum(s['bytes'].get('resume', 0) for s in steps.values()) / GB:7.1f} "
              f"{pins.kind(u['id']) or '-':5} {str(meta[k].get('complete'))[:5]:5} {u['path']}")


def _archived_rows(ctx: Ctx, cluster: str | None = None) -> list[dict]:
    """Archived units (index) and archived non-unit dirs (archive_log.csv): cluster, id, path, tar, GB, date."""
    rows, seen = [], set()
    for u in load_index(ctx)["units"].values():
        if u.get("status") == "archived" and (not cluster or u["cluster"] == cluster):
            a = u.get("archive") or {}
            rows.append({"cluster": u["cluster"], "id": u.get("id", ""), "path": u["path"], "tar": a.get("tar", ""),
                         "gb": _gb(float(a.get("bytes") or 0)), "at": a.get("archived_at") or a.get("at", ""),
                         "sha256": a.get("sha256", ""), "reason": a.get("reason", "")})
            seen.add((u["cluster"], u["path"]))
    for c in ([cluster] if cluster else list(clusters(ctx))):
        for path, r in archived_paths(ctx, c).items():
            if (c, path) not in seen:
                rows.append({"cluster": c, "id": r.get("unit_id") or r.get("target", ""), "path": path,
                             "tar": r["tar"], "gb": _gb(float(r.get("bytes") or 0)), "at": r["at"],
                             "sha256": r.get("sha256", ""), "reason": r.get("reason", "")})
    return rows


def cmd_ls_archived(ctx: Ctx, cluster: str | None) -> None:
    print(f"{'cluster':8} {'id':40} {'GB':>8} {'archived':10} path -> tar")
    for r in sorted(_archived_rows(ctx, cluster), key=lambda r: r["at"]):
        print(f"{r['cluster']:8} {r['id'][:40]:40} {r['gb']:8.1f} {r['at'][:10]:10} {r['path']} -> {r['tar']}")


def cmd_show(ctx: Ctx, q: str) -> None:
    _, units, meta, pins = _rows(ctx)
    hits = [(k, u) for k, u in units.items() if u["id"] == q] or [(k, u) for k, u in units.items() if q in k]
    arch = [r for r in _archived_rows(ctx) if r["id"] == q] or [r for r in _archived_rows(ctx) if q in r["path"]]
    for r in arch:
        print(f"{r['id']}  [{r['cluster']}] {r['path']}  ARCHIVED {r['at'][:10]}  {r['gb']:.1f} GB\n"
              f"  tar: {r['tar']}\n  sha256: {r['sha256']}\n  reason: {r['reason']}\n"
              f"  restore: kit-storage restore {r['id'] if '/' not in r['id'] and r['id'] else r['path']} "
              f"--cluster {r['cluster']} --apply   (by hand: tar {'-I zstd ' if r['tar'].endswith('.zst') else ''}"
              f"-b 2048 -xf {r['tar']} -C {os.path.dirname(r['path'])})")
    if not hits and not arch:
        raise SystemExit(f"no unit matches {q!r} (run `kit-storage scan`?)")
    for k, u in hits:
        print(f"{u['id']}  [{u['cluster']}] {u['path']}  {_gb(u.get('bytes_total')):.1f} GB  storage={u.get('storage')}")
        print(f"  group={u.get('group')} layout={u.get('layout')} meta={json.dumps(meta[k], default=str)}")
        if pins.of(u["id"]):
            print(f"  pins ({pins.kind(u['id'])}): " + "; ".join(pins.of(u["id"])))
        if pins.ref_steps.get(u["id"]):
            print(f"  referenced steps: {sorted(pins.ref_steps[u['id']])}")
        ttl = u.get("storage") == "ttl"
        exp = lambda t: "-" if not t else time.strftime("%Y-%m-%d", time.localtime(t + ttl_days(ctx, u["cluster"]) * DAY))
        if ttl:
            print(f"  TTL via {u.get('ttl_link')}: oldest file expires ~{exp(u.get('ttl_oldest'))}")
        print(f"  {'step':>8} {'GB':>7} {'weights':>8} {'resume':>7} loadable complete partial resumable"
              + ("  expires" if ttl else ""))
        for s, v in sorted((u.get("steps") or {}).items(), key=lambda x: int(x[0])):
            b = v["bytes"]
            print(f"  {s:>8} {_gb(v.get('total')):7.2f} {_gb(b.get('weights')):8.2f} {_gb(b.get('resume')):7.2f} "
                  f"{v['loadable']!s:8} {v['complete']!s:8} {v['partial']!s:7} {v['resumable']!s:9}"
                  + (f"  ~{exp(v.get('ttl_oldest'))}" if ttl else ""))


def cmd_quota(ctx: Ctx, cluster: str | None) -> None:
    for c, cc in clusters(ctx).items():
        if (cluster and c != cluster) or not cc.get("quota_cmd"):
            continue
        p = run_shell(ctx, c, cc["quota_cmd"])
        print(f"== {c}\n{p.stdout.strip() or p.stderr.strip()}")


SINK_DEFAULTS = ["~/.cache/huggingface/hub/*", "~/.cache/uv", "~/.cache/pip", "~/tmp"]


def cmd_sinks(ctx: Ctx, cluster: str, read: bool) -> None:
    """du of non-registry space: the project's `sinks` globs + common caches. du on network storage is slow, so it
    runs detached; read it later with --read."""
    proj = ctx.cfg.get("project", ctx.main.name)
    out = f"~/tmp/kit_storage_sinks_{proj}"
    if read:
        p = run_shell(ctx, cluster, f"cat {out}/done 2>/dev/null; sort -nr {out}/du.txt 2>/dev/null | head -60; "
                                    f"cat {out}/hardlinks.txt 2>/dev/null")
        print(p.stdout or p.stderr)
        return
    globs = (ctx.cfg.get("sinks") or {}).get(cluster, []) + SINK_DEFAULTS
    hf = (ctx.cfg.get("hf_caches") or {}).get(cluster, [])
    script = (f"mkdir -p {out} && rm -f {out}/done && cd ~ && ( ls -d {' '.join(globs)} 2>/dev/null | "
              f"xargs -r -P8 -n4 du -s --block-size=1G > {out}/du.txt 2>/dev/null; ")
    for h in hf:  # blobs with nlink>1 are shared with another cache dir: deleting one copy frees nothing
        script += (f"echo '{h}: GB in blobs with nlink=1 (really freed by deleting):' >> {out}/hardlinks.txt; "
                   f"find {h} -type f -links 1 -printf '%s\\n' 2>/dev/null | awk '{{s+=$1}} END {{print s/2^30}}' "
                   f">> {out}/hardlinks.txt; ")
    script += f"date > {out}/done )"
    run_shell(ctx, cluster, f"rm -f {out}/hardlinks.txt; nohup bash -c {shlex.quote(script)} >/dev/null 2>&1 &")
    print(f"started on {cluster}; read in 10-20 min with: kit-storage sinks {cluster} --read")


# ------------------------------------------------------------------ TTL: expiry and promote


DAY = 86400


def ttl_days(ctx: Ctx, cluster: str) -> float:
    return float(clusters(ctx).get(cluster, {}).get("ttl_days", 60))


def ttl_report(ctx: Ctx, cluster: str | None = None, warn_days: float = 14, now: float | None = None) -> list[dict]:
    """One row per TTL unit (and per expired TTL symlink): when its files expire and whether that matters.

    Expiry is per FILE (oldest ctime + ttl_days; see agent.oldest_ctime): a run's early steps go before its newest.
    `level` is ERROR for an expired unit that is pinned/promote-listed, WARN when such a unit has a step that must
    stay (newest loadable, referenced, best-eval) expiring within `warn_days`, else "". Pinned = hard/soft pins:
    storage.yaml keep/promote, repo references, adapter pins (cited runs)."""
    now = time.time() if now is None else now
    idx = load_index(ctx)
    units = present_units(idx)
    adapter = load_adapter(ctx)
    meta = unit_meta(ctx, units, adapter)
    pins = compute_pins(ctx, units, adapter)
    pc = ctx.cfg.get("pins") or {}
    promote = set(pc.get("promote") or {})
    # expired units are not "present", so compute_pins never saw them: repo references + storage.yaml pins
    # (adapter pins, i.e. cited runs, need the unit's record and are not checked for them)
    gone = {u.get("id", "") for u in idx["units"].values() if u.get("status") == "expired"}
    gone_refs = scan_repo_refs(ctx.repo, pc.get("ref_globs") or [], gone, pc.get("ref_exclude") or [])
    rows = []
    for k, u in sorted(idx["units"].items()):
        if cluster and u["cluster"] != cluster:
            continue
        uid = u.get("id", "")
        pinned = pins.kind(uid) or ("promote" if uid in promote else "")
        if u.get("status") == "expired":
            pinned = pinned or ("hard" if uid in (pc.get("keep") or {}) else "soft" if uid in gone_refs else "")
            rows.append({"cluster": u["cluster"], "id": uid, "path": u["path"], "status": "expired", "pin": pinned,
                         "days_left": None, "must_keep_days_left": None, "promote_listed": uid in promote,
                         "level": "ERROR" if pinned else "", "why": "symlink target gone (TTL expired)"})
            continue
        if u.get("status") != "present" or u.get("storage") != "ttl":
            continue
        days = ttl_days(ctx, u["cluster"])
        steps = {int(s): v for s, v in (u.get("steps") or {}).items()}
        loadable = [s for s, v in steps.items() if v.get("loadable")]
        must = set(pins.ref_steps.get(uid, set())) | ({max(loadable)} if loadable else set())
        best = meta.get(k, {}).get("best_eval_step")
        if str(best).lstrip("-").isdigit():
            must.add(int(best))

        def left(t):
            return None if t is None else round((t + days * DAY - now) / DAY, 1)
        must_left = [left(steps[s].get("ttl_oldest")) for s in sorted(must) if s in steps]
        must_left = [x for x in must_left if x is not None]
        row = {"cluster": u["cluster"], "id": uid, "path": u["path"], "status": "present", "pin": pinned,
               "gb": _gb(u.get("bytes_total")), "days_left": left(u.get("ttl_oldest")),
               "must_keep_days_left": min(must_left) if must_left else None, "promote_listed": uid in promote,
               "steps_left": {s: left(v.get("ttl_oldest")) for s, v in sorted(steps.items())},
               "level": "", "why": ""}
        soonest = row["must_keep_days_left"] if row["must_keep_days_left"] is not None else row["days_left"]
        if pinned and soonest is not None and soonest <= warn_days:
            row["level"] = "WARN"
            row["why"] = (f"{'listed in pins.promote but not promoted yet' if uid in promote else 'pinned'}: "
                          f"a step to keep expires in {soonest} d; run `kit-storage promote {uid} --cluster "
                          f"{u['cluster']}`" + ("" if uid in promote else " after adding it to pins.promote"))
        elif uid in promote:
            row["why"] = "listed in pins.promote: not promoted yet"
        rows.append(row)
    return rows


def cmd_ttl(ctx: Ctx, cluster: str | None, warn_days: float) -> int:
    rows = ttl_report(ctx, cluster, warn_days)
    print(f"{'lvl':5} {'cluster':7} {'id':40} {'GB':>7} {'first':>6} {'keep':>6} {'pin':7} note   "
          f"(days left: oldest file / oldest file of a step that must stay)")
    for r in sorted(rows, key=lambda r: (r["level"] == "", r["must_keep_days_left"] or r["days_left"] or -1)):
        f = lambda x: "-" if x is None else f"{x:.0f}"
        print(f"{r['level'] or '-':5} {r['cluster']:7} {r['id'][:40]:40} {r.get('gb', 0):7.1f} {f(r['days_left']):>6} "
              f"{f(r['must_keep_days_left']):>6} {r['pin'] or '-':7} {r['why'] or r['status']}")
    n = sum(1 for r in rows if r["level"])
    print(f"{len(rows)} TTL units, {n} need attention")
    return 1 if n else 0


def promote(ctx: Ctx, uid: str, cluster: str, apply: bool, min_idle_s: float = 1800,
            skip_quota: bool = False) -> int:
    """Copy one TTL unit (or the TTL symlink above it) into permanent space. Needs the unit in storage.yaml
    `pins.promote` (the decision to keep is reviewed in git) and the unit not running / in use."""
    reason = ((ctx.cfg.get("pins") or {}).get("promote") or {}).get(uid)
    if not reason:
        print(f"{uid} is not in storage.yaml pins.promote. Add `{uid}: <why we keep it>` there (and commit) first.")
        return 2
    c = clusters(ctx)[cluster]
    found = _resolve_target(ctx, uid, cluster)
    if isinstance(found, int):
        return found
    path, u, meta = found
    if meta.get("state") == "running" or meta.get("in_use"):
        print(f"REFUSED {uid}: running or in use (state={meta.get('state')}, in_use={meta.get('in_use')})")
        return 1
    spec = next((s for s in unit_specs(ctx, cluster) if u and s["glob"] == u.get("unit_glob")), {})
    params = agent_params(ctx, cluster, "promote", unit=path, apply=apply, reason=reason,
                          exclude=spec.get("promote_exclude") or [], min_idle_s=min_idle_s,
                          quota=None if skip_quota else c.get("perm_quota"))
    r = run_agent(ctx, cluster, params, timeout=6 * 3600)
    gb = _gb(r.get("bytes"))
    if not r.get("ok"):
        print(f"REFUSED {uid}: {r.get('error')}")
        return 1
    if r.get("noop"):
        print(f"{uid}: {r['message']}")
        return 0
    print(f"{uid}: {'copied' if apply else 'would copy'} {r['link']} <- {r['src']}\n"
          f"  {r['n_files']} files, {gb:.1f} GB, {r['n_links']} symlinks"
          + (f"; excluded (left in TTL, symlinked): {r['excluded']} {_gb(r['excluded_bytes']):.1f} GB"
             if r.get("excluded") else "")
          + (f"\n  permanent quota: {_gb(r['quota_used_bytes']):.0f} GB used before the copy"
             if r.get("quota_used_bytes") is not None else ""))
    if apply:
        log = ctx.state / "promote_log.csv"
        new = not log.exists()
        with open(log, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["at", "cluster", "unit_id", "link", "from", "bytes", "excluded", "reason"])
            w.writerow([time.strftime("%Y-%m-%dT%H:%M:%S%z"), cluster, uid, r["link"], r["src"], r["bytes"],
                        ";".join(r.get("excluded") or []), reason])
        scan(ctx, cluster)
    else:
        print(f"dry run; apply with: kit-storage promote {uid} --cluster {cluster} --apply")
    return 0


def _resolve_target(ctx: Ctx, target: str, cluster: str, root: str | None = None):
    """A unit id (present in the index on `cluster`) or a path (absolute, or relative to `root`, by default the
    cluster's `perm_root`) -> (path, unit record or None, adapter meta). An int is a return code (message printed)."""
    units = present_units(load_index(ctx))
    here = [(k, u) for k, u in units.items() if u["id"] == target and u["cluster"] == cluster]
    if len(here) > 1:
        print(f"{len(here)} present units with id {target} on {cluster}: name the path instead")
        return 2
    if here:
        k, u = here[0]
        return u["path"], u, unit_meta(ctx, units, load_adapter(ctx)).get(k, {})
    root = root or clusters(ctx)[cluster].get("perm_root")
    if "/" not in target or (not target.startswith("/") and not root):
        print(f"no present unit {target} on {cluster} (run `kit-storage scan --cluster {cluster}`); a non-unit dir "
              f"is named by its path (absolute, or relative to the cluster's root)")
        return 2
    path = target if target.startswith("/") else root.rstrip("/") + "/" + target
    by_path = [(k, u) for k, u in units.items() if u["cluster"] == cluster and u["path"] == path]
    if by_path:
        k, u = by_path[0]
        return path, u, unit_meta(ctx, units, load_adapter(ctx)).get(k, {})
    return path, None, {}


def demote(ctx: Ctx, target: str, cluster: str, apply: bool, min_idle_s: float = 1800) -> int:
    """Move one permanent unit (or a dir matching the cluster's `demote_globs`) into TTL space, leaving a symlink.
    Needs `pins.demote: {target: why}` in storage.yaml (reviewed in git). Reversible with `promote` until it expires."""
    pc = ctx.cfg.get("pins") or {}
    reason = (pc.get("demote") or {}).get(target)
    if not reason:
        print(f"{target} is not in storage.yaml pins.demote. Add `{target}: <why it can live in TTL>` there first.")
        return 2
    if target in (pc.get("promote") or {}) or target in (pc.get("keep") or {}):
        print(f"REFUSED {target}: also listed in pins.promote/keep; pick one")
        return 2
    c = clusters(ctx)[cluster]
    if not (c.get("ttl_root") and c.get("perm_root")):
        print(f"{cluster}: storage.yaml needs ttl_root and perm_root for demote")
        return 2
    found = _resolve_target(ctx, target, cluster)
    if isinstance(found, int):
        return found
    path, u, meta = found
    if u is not None and (pc.get("keep") or {}).get(u["id"]):
        print(f"REFUSED {target}: hard-pinned (pins.keep)")
        return 1
    if meta.get("state") == "running" or meta.get("in_use"):
        print(f"REFUSED {target}: running or in use (state={meta.get('state')}, in_use={meta.get('in_use')})")
        return 1
    params = agent_params(ctx, cluster, "demote", path=path, apply=apply, reason=reason, min_idle_s=min_idle_s,
                          perm_root=c["perm_root"], ttl_root=c["ttl_root"], ttl_quota=c.get("ttl_quota"))
    r = run_agent(ctx, cluster, params, timeout=6 * 3600)
    if not r.get("ok"):
        print(f"REFUSED {target}: {r.get('error')}")
        return 1
    if r.get("noop"):
        print(f"{target}: {r['message']}")
        return 0
    print(f"{target}: {'moved' if apply else 'would move'} {r['path']} -> {r['dest']}\n"
          f"  {r['n_files']} files, {_gb(r['bytes']):.1f} GB ({_gb(r['disk_bytes']):.1f} GB on disk freed in "
          f"permanent space), {r['n_links']} symlinks"
          + (f"; TTL used before: {_gb(r['ttl_used_bytes']):.0f} GB" if r.get("ttl_used_bytes") is not None else ""))
    if apply:
        log = ctx.state / "demote_log.csv"
        new = not log.exists()
        with open(log, "a", newline="") as f:
            wr = csv.writer(f)
            if new:
                wr.writerow(["at", "cluster", "target", "path", "to", "bytes", "reason"])
            wr.writerow([time.strftime("%Y-%m-%dT%H:%M:%S%z"), cluster, target, r["path"], r["dest"], r["bytes"],
                         reason])
    else:
        print(f"dry run; apply with: kit-storage demote {target} --cluster {cluster} --apply")
    return 0


# ------------------------------------------------------------------ archive / restore


ARCHIVE_LOG_COLS = ["at", "cluster", "action", "target", "unit_id", "path", "tar", "sha256", "bytes", "tar_bytes",
                    "n_files", "reason", "host", "job_finished"]


def archive_log_rows(ctx: Ctx) -> list[dict]:
    p = ctx.state / "archive_log.csv"
    if not p.exists():
        return []
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def archived_paths(ctx: Ctx, cluster: str) -> dict[str, dict]:
    """path -> its latest archive_log.csv row, for paths whose latest logged action is `archive`."""
    last = {}
    for r in archive_log_rows(ctx):
        if r["cluster"] == cluster:
            last[r["path"]] = r
    return {p: r for p, r in last.items() if r["action"] == "archive"}


def _log_job(ctx: Ctx, cluster: str, st: dict) -> bool:
    """Append a finished job to archive_log.csv once. True if it was new."""
    res = st.get("result") or {}
    rows = archive_log_rows(ctx)
    if any(r["job_finished"] == st.get("finished") and r["path"] == st.get("path") for r in rows):
        return False
    p = ctx.state / "archive_log.csv"
    new = not p.exists()
    with open(p, "a", newline="") as f:
        wr = csv.writer(f)
        if new:
            wr.writerow(ARCHIVE_LOG_COLS)
        wr.writerow([time.strftime("%Y-%m-%dT%H:%M:%S%z"), cluster, st.get("kind"), res.get("target", ""),
                     res.get("unit_id", ""), st.get("path"), res.get("tar") or st.get("tar"), res.get("sha256", ""),
                     res.get("bytes", ""), res.get("tar_bytes", ""), res.get("n_files", ""), res.get("reason", ""),
                     res.get("host", ""), st.get("finished")])
    return True


def _archive_cfg(ctx: Ctx, cluster: str) -> dict | None:
    c = clusters(ctx)[cluster]
    root = c.get("archive_src_root") or c.get("perm_root")
    if not (c.get("archive_root") and root):
        print(f"{cluster}: storage.yaml needs archive_root and archive_src_root (or perm_root) for archive/restore")
        return None
    return {"archive_root": c["archive_root"], "src_root": root, "archive_globs": c.get("archive_globs") or [],
            "quota": c.get("archive_quota"), "compress": c.get("archive_compress") or "none",
            "host": c.get("archive_host")}


def _archived_unit(ctx: Ctx, target: str, cluster: str) -> dict | None:
    for u in load_index(ctx)["units"].values():
        if u["cluster"] == cluster and u.get("status") == "archived" and target in (u.get("id"), u["path"]):
            return u
    return None


def _fmt_job(st: dict) -> str:
    s = f"{st.get('kind', '?')} {st.get('status')} phase={st.get('phase', '-')} {st.get('path')}"
    if st.get("partial_bytes") is not None:
        s += f"  ({_size(st['partial_bytes'])} written)"
    if st.get("error"):
        s += f"\n    error: {st['error']}"
    if st.get("status") in ("running", "queued", "dead", "failed") and st.get("log"):
        s += f"\n    log: {st['log']}"
    return s


def archive_status(ctx: Ctx, cluster: str, paths: list[str], kind: str = "archive", quiet: bool = False) -> list[dict]:
    """Read the cluster-side job states; log finished ones to archive_log.csv (once) and rescan if any were new."""
    ac = _archive_cfg(ctx, cluster) or {}
    r = run_agent(ctx, cluster, agent_params(ctx, cluster, "archive_status", paths=paths, kind=kind),
                  host=ac.get("host"))
    new = False
    for st in r["jobs"]:
        if st.get("status") == "done":
            new |= _log_job(ctx, cluster, st)
        if not quiet and st.get("status") != "none":
            print(_fmt_job(st))
    if new and unit_specs(ctx, cluster):
        scan(ctx, cluster)
    return r["jobs"]


def _wait_jobs(ctx: Ctx, cluster: str, paths: list[str], kind: str, wait_s: float) -> int:
    t0 = time.time()
    while True:
        jobs = archive_status(ctx, cluster, paths, kind, quiet=True)
        live = [j for j in jobs if j.get("status") in ("queued", "running")]
        if not live or time.time() - t0 >= wait_s:
            break
        time.sleep(min(5, max(0.5, wait_s / 20)))
    for j in jobs:
        print(_fmt_job(j))
    if live:
        print(f"{len(live)} still running on {cluster}; check with: kit-storage {'archive' if kind == 'archive' else 'restore'}"
              f" {' '.join(paths)} --cluster {cluster} --status")
    return 1 if any(j.get("status") in ("failed", "dead") for j in jobs) else 0


def archive(ctx: Ctx, targets: list[str], cluster: str, apply: bool, min_idle_s: float = 1800,
            wait_s: float = 60) -> int:
    """Tar units / archive_globs dirs into the cluster's archive_root, verify, leave `<path>.ARCHIVED.json`, delete
    the dir. Needs `pins.archive: {target: why}` (reviewed in git). Dry run unless apply; apply starts a detached
    worker on the cluster (a login node, if only those mount the archive) and waits up to wait_s for it."""
    ac = _archive_cfg(ctx, cluster)
    if ac is None:
        return 2
    pc = ctx.cfg.get("pins") or {}
    items, rc = [], 0
    for t in targets:
        reason = (pc.get("archive") or {}).get(t)
        if not reason:
            print(f"{t} is not in storage.yaml pins.archive. Add `{t}: <why it can leave fast storage>` there first.")
            rc = 2
            continue
        if t in (pc.get("keep") or {}) or t in (pc.get("promote") or {}) or t in (pc.get("demote") or {}):
            print(f"REFUSED {t}: also listed in pins.keep/promote/demote; pick one")
            rc = 2
            continue
        au = _archived_unit(ctx, t, cluster)
        if au is not None:
            items.append({"target": t, "path": au["path"], "reason": reason, "unit_id": au.get("id", "")})
            continue
        found = _resolve_target(ctx, t, cluster, root=ac["src_root"])
        if isinstance(found, int):
            rc = max(rc, found)
            continue
        path, u, meta = found
        if u is not None and (pc.get("keep") or {}).get(u["id"]):
            print(f"REFUSED {t}: hard-pinned (pins.keep)")
            rc = max(rc, 1)
            continue
        if meta.get("state") == "running" or meta.get("in_use"):
            print(f"REFUSED {t}: running or in use (state={meta.get('state')}, in_use={meta.get('in_use')})")
            rc = max(rc, 1)
            continue
        items.append({"target": t, "path": path, "reason": reason, "unit_id": u["id"] if u else ""})
    if not items:
        return rc
    params = agent_params(ctx, cluster, "archive", items=items, apply=apply, min_idle_s=min_idle_s,
                          archive_root=ac["archive_root"], src_root=ac["src_root"],
                          archive_globs=ac["archive_globs"], quota=ac["quota"], compress=ac["compress"],
                          agent_src=AGENT_SRC.read_text())
    r = run_agent(ctx, cluster, params, timeout=3 * 3600, host=ac["host"])
    started = []
    for x in r["results"]:
        if not x.get("ok"):
            print(f"REFUSED {x['target']}: {x.get('error')}")
            rc = max(rc, 1)
        elif x.get("noop"):
            print(f"{x['target']}: {x['message']}")
        else:
            print(f"{x['target']}: {'archiving' if apply else 'would archive'} {x['path']}\n"
                  f"  -> {x['tar']}{'  (resuming: tar written, re-verifying)' if x.get('resume') else ''}\n"
                  f"  {x['n_files']} files, {x['n_dirs']} dirs, {x['n_links']} symlinks, {_size(x['bytes'])} "
                  f"({_size(x['disk_bytes'])} on disk freed)\n  restore: {x['restore']}")
            if x.get("started"):
                started.append(x["path"])
    q = r.get("quota_used") or {}
    if q:
        print("archive quota used before: " + ", ".join(
            ([f"{_gb(q['used_bytes']):.0f} GB"] if "used_bytes" in q else [])
            + ([f"{q['used_files']} files"] if "used_files" in q else [])))
    if not apply:
        if any(x.get("ok") and not x.get("noop") for x in r["results"]):
            print(f"dry run; apply with: kit-storage archive {' '.join(targets)} --cluster {cluster} --apply")
        return rc
    if started:
        w = r.get("worker") or {}
        print(f"worker pid {w.get('pid')} on {r.get('host')}; log {w.get('log')}")
        rc = max(rc, _wait_jobs(ctx, cluster, started, "archive", wait_s))
    return rc


def restore(ctx: Ctx, targets: list[str], cluster: str, apply: bool, wait_s: float = 60) -> int:
    """Untar archived dirs back where they were (the tar stays in archive space). A unit id, or a path (absolute or
    relative to archive_src_root). Finds the tar from the stub, the index, or archive_log.csv."""
    ac = _archive_cfg(ctx, cluster)
    if ac is None:
        return 2
    items, rc = [], 0
    for t in targets:
        au = _archived_unit(ctx, t, cluster)
        if au is not None:
            path, rec = au["path"], au.get("archive") or {}
        elif "/" in t:
            path = t if t.startswith("/") else ac["src_root"].rstrip("/") + "/" + t
            rec = archived_paths(ctx, cluster).get(path) or {}
        else:
            print(f"no archived unit {t} on {cluster}; name a path instead")
            rc = 2
            continue
        rec = {k: v for k, v in rec.items() if v not in ("", None)}
        for k in ("bytes", "n_files"):
            if isinstance(rec.get(k), str):
                rec[k] = int(rec[k])
        items.append({"target": t, "path": path, "tar": rec.get("tar"), "record": rec})
    if not items:
        return rc
    r = run_agent(ctx, cluster, agent_params(ctx, cluster, "restore", items=items, apply=apply,
                                             agent_src=AGENT_SRC.read_text()), host=ac["host"])
    started = []
    for x in r["results"]:
        if not x.get("ok"):
            print(f"REFUSED {x['target']}: {x.get('error')}")
            rc = max(rc, 1)
        elif x.get("noop"):
            print(f"{x['target']}: {x['message']}")
        else:
            print(f"{x['target']}: {'restoring' if apply else 'would restore'} {x['tar']} -> {x['path']}"
                  f" ({x.get('n_files')} files, {_size(x.get('bytes'))})\n  by hand: {x['restore']}")
            if x.get("started"):
                started.append(x["path"])
    if not apply:
        if any(x.get("ok") and not x.get("noop") for x in r["results"]):
            print(f"dry run; apply with: kit-storage restore {' '.join(targets)} --cluster {cluster} --apply")
        return rc
    if started:
        rc = max(rc, _wait_jobs(ctx, cluster, started, "restore", wait_s))
    return rc


# ------------------------------------------------------------------ CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kit-storage", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help=f"path to {CONFIG_NAME} (default: the current repo's)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan"); p.add_argument("--cluster", action="append"); p.add_argument("--full", action="store_true")
    p = sub.add_parser("du"); p.add_argument("--by", default="cluster,group")
    p = sub.add_parser("ls"); p.add_argument("--cluster"); p.add_argument("--min-gb", type=float, default=0)
    p.add_argument("--unpinned", action="store_true")
    p.add_argument("--archived", action="store_true", help="archived units and dirs, and where their tars are")
    p = sub.add_parser("show"); p.add_argument("unit")
    sub.add_parser("pins")
    p = sub.add_parser("plan"); p.add_argument("--cluster", action="append"); p.add_argument("--unit", nargs="+")
    p.add_argument("--keep-steps", choices=["all", "last_cited_best"]); p.add_argument("--grace-days", type=float)
    p.add_argument("--prune-ttl", action="store_true")
    p.add_argument("--release", nargs="+", help="OVERRIDE: unit ids to release (needs --cluster, one)")
    p.add_argument("--keep-step", action="append", default=[], help="ID:STEP kept by --release")
    p.add_argument("--include-hard", action="store_true")
    p = sub.add_parser("prune"); p.add_argument("plan"); p.add_argument("--apply", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("ttl"); p.add_argument("--cluster"); p.add_argument("--days", type=float, default=14)
    p = sub.add_parser("promote"); p.add_argument("unit"); p.add_argument("--cluster", required=True)
    p.add_argument("--apply", action="store_true"); p.add_argument("--min-idle-min", type=float, default=30)
    p.add_argument("--skip-quota-check", action="store_true")
    p = sub.add_parser("demote"); p.add_argument("targets", nargs="+"); p.add_argument("--cluster", required=True)
    p.add_argument("--apply", action="store_true"); p.add_argument("--min-idle-min", type=float, default=30)
    p = sub.add_parser("archive"); p.add_argument("targets", nargs="*"); p.add_argument("--cluster", required=True)
    p.add_argument("--apply", action="store_true"); p.add_argument("--min-idle-min", type=float, default=30)
    p.add_argument("--wait", type=float, default=60, help="seconds to wait for the detached worker (default 60)")
    p.add_argument("--status", action="store_true", help="job states (all jobs when no targets); logs finished ones")
    p = sub.add_parser("restore"); p.add_argument("targets", nargs="*"); p.add_argument("--cluster", required=True)
    p.add_argument("--apply", action="store_true"); p.add_argument("--wait", type=float, default=60)
    p.add_argument("--status", action="store_true")
    p = sub.add_parser("quota"); p.add_argument("--cluster")
    p = sub.add_parser("sinks"); p.add_argument("cluster"); p.add_argument("--read", action="store_true")
    a = ap.parse_args(argv)
    ctx = load_ctx(config=a.config)
    if a.cmd == "scan":
        for c in a.cluster or list(clusters(ctx)):
            if not unit_specs(ctx, c):
                continue
            r = scan(ctx, c, a.full)
            print(f"{c}: {len(r['records'])} units in {r['seconds']}s" + (f", {len(r['errors'])} errors" if r["errors"] else ""))
            for e in r["errors"][:10]:
                print("  " + e)
            rows = ttl_report(ctx, c)
            if rows:
                n = sum(1 for x in rows if x["level"])
                print(f"  {len(rows)} TTL units" + (f", {n} pinned ones expiring or expired: kit-storage ttl" if n else ""))
    elif a.cmd == "du":
        cmd_du(ctx, a.by.split(","))
    elif a.cmd == "ls":
        cmd_ls(ctx, a.cluster, a.min_gb, a.unpinned, a.archived)
    elif a.cmd == "show":
        cmd_show(ctx, a.unit)
    elif a.cmd == "pins":
        _, units, _, pins = _rows(ctx)
        for uid in sorted(set(pins.hard) | set(pins.soft)):
            print(f"{pins.kind(uid):4} {uid}: {'; '.join(pins.of(uid))}"
                  + (f"  steps {sorted(pins.ref_steps[uid])}" if pins.ref_steps.get(uid) else ""))
    elif a.cmd == "plan":
        if a.release:
            if not a.cluster or len(a.cluster) != 1:
                raise SystemExit("--release needs exactly one --cluster")
            keep = defaultdict(set)
            for ks in a.keep_step:
                uid, st = ks.rsplit(":", 1)
                keep[uid].add(int(st))
            plan = plan_release(ctx, a.cluster[0], set(a.release), dict(keep), a.include_hard)
        else:
            ov = {k: v for k, v in {"keep_steps": a.keep_steps, "grace_days": a.grace_days,
                                     "prune_ttl": a.prune_ttl or None}.items() if v is not None}
            plan = make_plan(ctx, set(a.cluster or []) or None, set(a.unit or []) or None, ov)
        path = save_plan(ctx, plan)
        print_plan(plan)
        print(f"plan: {path}\nreview: kit-storage prune {path} -v   (dry run on the cluster)")
    elif a.cmd == "prune":
        return prune(ctx, Path(a.plan), a.apply, a.verbose)
    elif a.cmd == "ttl":
        return cmd_ttl(ctx, a.cluster, a.days)
    elif a.cmd == "promote":
        return promote(ctx, a.unit, a.cluster, a.apply, a.min_idle_min * 60, a.skip_quota_check)
    elif a.cmd == "demote":
        rcs = [demote(ctx, t, a.cluster, a.apply, a.min_idle_min * 60) for t in a.targets]
        if a.apply:
            scan(ctx, a.cluster)   # demoted units now show as storage=ttl
        return max(rcs)
    elif a.cmd in ("archive", "restore"):
        if a.status:
            paths = []
            ac = _archive_cfg(ctx, a.cluster) or {}
            for t in a.targets:
                au = _archived_unit(ctx, t, a.cluster)
                present = [u for u in present_units(load_index(ctx)).values() if u["id"] == t and u["cluster"] == a.cluster]
                paths.append(au["path"] if au else present[0]["path"] if present else
                             t if t.startswith("/") else ac.get("src_root", "").rstrip("/") + "/" + t)
            jobs = archive_status(ctx, a.cluster, paths, a.cmd)
            return 1 if any(j.get("status") in ("failed", "dead") for j in jobs) else 0
        if not a.targets:
            raise SystemExit(f"kit-storage {a.cmd}: name targets (or pass --status)")
        if a.cmd == "archive":
            return archive(ctx, a.targets, a.cluster, a.apply, a.min_idle_min * 60, a.wait)
        return restore(ctx, a.targets, a.cluster, a.apply, a.wait)
    elif a.cmd == "quota":
        cmd_quota(ctx, a.cluster)
    elif a.cmd == "sinks":
        cmd_sinks(ctx, a.cluster, a.read)
    return 0


if __name__ == "__main__":
    sys.exit(main())
