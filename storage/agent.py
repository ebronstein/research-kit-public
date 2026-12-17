# kit-storage cluster agent: executes ON a cluster login node (or locally in tests).
#
# Shipped over ssh as `python3 -` stdin, followed by `main(PARAMS)`. Must stay stdlib-only and Python 3.8
# compatible (old system pythons on login nodes), with no `from __future__` imports.
#
# Terms. A UNIT is one deletable checkpoint dir (a training run's output dir), found by a glob. Its STEPS are
# subdirs matching the layout's `step_re` (optionally under `step_parent`). Every path in a step belongs to a ROLE
# given by globs relative to the step dir:
#   weights  what evals load (adapter, HF export, model shards when nothing else holds the model)
#   resume   what exists only to resume training (optimizer, FSDP/trainer state)
#   other    everything else
# A step is LOADABLE when its weights globs match non-empty files. It is COMPLETE when the save finished: the
# layout's `complete_marker` glob matches a non-empty file (or, with no marker, when it is loadable). It is
# PARTIAL when a marker is configured, it is not complete and it holds resume/weights files (an aborted save).
# It is RESUMABLE when complete and it has resume files.
#
# Ops:
#   scan   READ-ONLY. Describe every unit under the configured globs. Units whose fingerprint equals the caller's
#          index are reported without a re-walk.
#   prune  Delete an explicit list of actions from a reviewed plan, re-verifying every guard right before each
#          deletion (see _check_action). Dry run unless params["apply"].
#   promote  Copy a TTL-backed unit into permanent space: the unit (or the ancestor dir that is the symlink into a
#          TTL prefix) is byte-copied next to the symlink, verified, then swapped in for it (see do_promote).
#          Dry run unless params["apply"]. Never deletes the TTL copy (it expires on its own).
#   demote   The reverse: move a permanent dir into TTL, leaving a symlink.
#   archive  Tar a dir into an archive filesystem, verify, leave a stub, delete it (detached worker; see below).
#   restore  Untar an archived dir back to where it was (detached worker).
#
# The result is printed as JSON after RESULT_MARKER so that login banners cannot corrupt it.

import glob
import hashlib
import json
import os
import re
import shutil
import sys
import time

RESULT_MARKER = "@@KIT_STORAGE_RESULT@@"
MANIFEST_NAME = "ckpt_manifest.json"
# Bump when step classification changes: plans made under an older rule are then refused (fingerprint mismatch).
SCAN_VERSION = 2   # 2: ttl_oldest per unit and per step for TTL units
ROLES = ("weights", "resume", "other")


# ------------------------------------------------------------------ sizes

def _entry_bytes(st):
    return getattr(st, "st_blocks", 0) * 512 or st.st_size


def tree_bytes(path):
    """Disk usage (st_blocks, what quotas count) of a file or tree, never following symlinks."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if not os.path.isdir(path) or os.path.islink(path):
        return _entry_bytes(st)
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        total += _entry_bytes(e.stat(follow_symlinks=False))
                except OSError:
                    continue
    return total


def _nonempty(path):
    """A non-empty file, or a dir holding at least one non-empty file."""
    try:
        if os.path.islink(path):
            return False
        if os.path.isfile(path):
            return os.path.getsize(path) > 0
        for root, _dirs, files in os.walk(path):
            for f in files:
                p = os.path.join(root, f)
                if not os.path.islink(p) and os.path.getsize(p) > 0:
                    return True
    except OSError:
        return False
    return False


# ------------------------------------------------------------------ layout

def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def _n_entries(path):
    try:
        return len(os.listdir(path))
    except OSError:
        return -1


def step_container(unit, layout):
    return os.path.join(unit, layout.get("step_parent") or "")


def list_steps(unit, layout):
    """[(step, path)] ascending."""
    rx = re.compile(layout["step_re"])
    base = step_container(unit, layout)
    out = []
    try:
        it = os.scandir(base)
    except OSError:
        return out
    with it:
        for e in it:
            m = rx.match(e.name)
            try:
                if m and e.is_dir(follow_symlinks=False):
                    out.append((int(m.group(1)), e.path))
            except OSError:
                continue
    out.sort()
    return out


def role_paths(step_dir, layout, role, links=False):
    """Paths in step_dir matching the role's globs (deduplicated, never the step dir itself). Symlinks are left out
    (never sized or deleted through) unless `links` (loadability: a final adapter symlinked to <out>/adapter)."""
    out = []
    for pat in layout.get(role) or []:
        for p in glob.glob(os.path.join(step_dir, pat)):
            if p not in out and os.path.normpath(p) != os.path.normpath(step_dir) and \
                    (links or not os.path.islink(p)):
                out.append(p)
    # a path under another matched path is already counted
    out.sort()
    keep = []
    for p in out:
        if not any(p.startswith(q.rstrip("/") + "/") for q in keep):
            keep.append(p)
    return keep


def _nonempty_follow(path):
    return _nonempty(os.path.realpath(path)) if os.path.islink(path) else _nonempty(path)


def is_loadable(step_dir, layout):
    """The model file itself is there: the layout's `loadable` globs (default: its weights globs)."""
    role = "loadable" if layout.get("loadable") else "weights"
    return any(_nonempty_follow(p) for p in role_paths(step_dir, layout, role, links=True))


def resume_paths(step_dir, layout):
    """Resume-role paths that are not (inside / around) a weights path: a resume glob like "*" means "everything
    but the weights"."""
    weights = role_paths(step_dir, layout, "weights", links=True)
    return [p for p in role_paths(step_dir, layout, "resume")
            if not any(p == w or p.startswith(w.rstrip("/") + "/") or w.startswith(p.rstrip("/") + "/")
                       for w in weights)]


def is_complete(step_dir, layout):
    marker = layout.get("complete_marker")
    if not marker:
        return is_loadable(step_dir, layout)
    return any(_nonempty(p) for p in glob.glob(os.path.join(step_dir, marker)))


def classify_step(step_dir, layout):
    weights = role_paths(step_dir, layout, "weights")
    resume = resume_paths(step_dir, layout)
    b = {"weights": sum(tree_bytes(p) for p in weights), "resume": sum(tree_bytes(p) for p in resume)}
    total = tree_bytes(step_dir)
    b["other"] = max(0, total - b["weights"] - b["resume"])
    loadable = is_loadable(step_dir, layout)
    complete = is_complete(step_dir, layout)
    has_resume = any(_nonempty(p) for p in resume)
    partial = bool(layout.get("complete_marker")) and not complete and (has_resume or loadable)
    return {"bytes": b, "total": total, "loadable": loadable, "complete": complete, "partial": partial,
            "resumable": complete and has_resume}


def fingerprint(unit, layout):
    """Cheap change detector: a few stats per step and per first-level entry of each step. Creating or deleting a
    step, or deleting files inside a step's subdir, changes it; so does the manifest. SCAN_VERSION is mixed in."""
    base = step_container(unit, layout)
    parts = ["scan:%d" % SCAN_VERSION, "real:%s" % os.path.realpath(unit), "unit:%d" % _mtime(base),
             "manifest:%d" % _mtime(os.path.join(unit, MANIFEST_NAME))]
    for step, path in list_steps(unit, layout):
        parts.append("%d:%d:%d" % (step, _mtime(path), _n_entries(path)))
        try:
            with os.scandir(path) as it:
                for e in sorted(it, key=lambda x: x.name):
                    if e.is_dir(follow_symlinks=False):
                        parts.append("%s:%d:%d" % (e.name, _mtime(e.path), _n_entries(e.path)))
        except OSError:
            pass
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def read_manifest(unit):
    try:
        with open(os.path.join(unit, MANIFEST_NAME)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _manifest_summary(m):
    """The manifest facts the planner uses. Schema 1 (storage/README.md): per checkpoint, whether the training-time
    policy owns it (and so prunes it itself) and which rules protect it."""
    out = dict((k, m[k]) for k in ("schema", "run_id", "training_complete", "completed_step", "n_steps",
                                    "best_eval_step", "resumable") if k in m)
    pol = m.get("policy")
    if isinstance(pol, dict):
        out["policy"] = dict((k, pol.get(k)) for k in ("keep_last", "keep_steps", "keep_train_state", "save_steps"))
    cks = {}
    for c in m.get("checkpoints") or []:
        try:
            cks[str(int(c["step"]))] = {"owned": bool(c.get("owned")), "protected": list(c.get("protected") or []),
                                        "train_state": c.get("train_state"), "saved_by_run": c.get("saved_by_run")}
        except (KeyError, TypeError, ValueError):
            continue
    if cks:
        out["checkpoints"] = cks
    return out


def best_eval_step(unit, spec, saved):
    """(best SAVED step by a metric in a jsonl file in the unit, last step logged there). spec = {file, metric,
    mode: min|max, step_key}. The last value logged for a step wins."""
    vals, last = {}, None
    try:
        with open(os.path.join(unit, spec["file"])) as f:
            for line in f:
                try:
                    r = json.loads(line)
                    v = r.get(spec["metric"])
                    s = int(r.get(spec.get("step_key", "step")))
                except (ValueError, TypeError, AttributeError):
                    continue
                last = s if last is None else max(last, s)
                if isinstance(v, (int, float)):
                    vals[s] = float(v)
    except (OSError, KeyError):
        return None, None
    cand = [(v, s) for s, v in vals.items() if s in set(saved)]
    if not cand:
        return None, last
    return (min(cand) if spec.get("mode", "min") == "min" else max(cand))[1], last


def oldest_ctime(path):
    """Oldest ctime (epoch s) of the regular files under path, never following symlinks; None if it has none.

    Some cleanup jobs go by creation time, which NFS may not expose, so ctime is the stand-in. It is never earlier than
    creation, so an estimate can only be late: plan on it with margin."""
    best = None
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        c = e.stat(follow_symlinks=False).st_ctime
                        best = c if best is None or c < best else best
                except OSError:
                    continue
    return None if best is None else int(best)


def _storage(real, ttl_prefixes):
    return "ttl" if any(real.startswith(p) for p in ttl_prefixes or []) else "permanent"


def describe(path, spec, layout, params, known, full):
    rec = {"path": path, "unit_glob": spec["glob"], "layout": spec["layout"]}
    if os.path.islink(path) and not os.path.exists(path):
        rec.update(status="expired", real_path=os.readlink(path))
        return rec
    real = os.path.realpath(path)
    rec.update(real_path=real, storage=_storage(real, params.get("ttl_prefixes")), status="present",
               mtime=_mtime(real) // 10 ** 9)
    steps = list_steps(path, layout)
    if not steps and path not in known and not spec.get("include_empty"):
        return None
    fp = fingerprint(path, layout)
    rec["fingerprint"] = fp
    if not full and known.get(path) == fp:
        rec["unchanged"] = True
        return rec
    detail = {}
    newest_mtime = rec["mtime"]
    ttl = rec["storage"] == "ttl"
    for step, sp in steps:
        detail[str(step)] = classify_step(sp, layout)
        if ttl:
            detail[str(step)]["ttl_oldest"] = oldest_ctime(sp)
        newest_mtime = max(newest_mtime, _mtime(sp) // 10 ** 9)
    if ttl:
        rec["ttl_oldest"] = oldest_ctime(real)
        link = ttl_link(path, params.get("ttl_prefixes"))
        rec["ttl_link"] = link   # the symlink `promote` replaces (the unit or an ancestor)
    m = read_manifest(path)
    summary = _manifest_summary(m)
    if layout.get("best_eval"):
        best, last = best_eval_step(path, layout["best_eval"], [int(k) for k in detail])
        if best is not None and summary.get("best_eval_step") is None:
            summary["best_eval_step"] = best
            summary["best_eval_from"] = layout["best_eval"].get("file")
        if last is not None:
            summary["last_logged_step"] = last  # training progress, for adapters that check completion
    rec.update(
        bytes_total=tree_bytes(real),
        steps=detail,
        mtime=newest_mtime,
        manifest=summary,
    )
    return rec


def do_scan(params):
    t0 = time.time()
    known = params.get("known") or {}
    full = bool(params.get("full"))
    out, seen, errors = [], set(), []
    for spec in params["units"]:
        layout = params["layouts"][spec["layout"]]
        for path in sorted(glob.glob(spec["glob"])):
            dangling = os.path.islink(path) and not os.path.exists(path)   # TTL target expired: report it
            if not os.path.isdir(path) and not dangling:
                continue
            try:
                real = os.path.realpath(path)
                if real in seen:
                    continue
                rec = describe(path, spec, layout, params, known, full)
                if rec is None:
                    continue
                seen.add(real)
                out.append(rec)
            except Exception as e:  # keep crawling past one bad dir
                errors.append("%s: %r" % (path, e))
    reported = set(r["path"] for r in out)
    for spec in params["units"]:   # units archived by `archive`: a stub where the dir was
        for stub in sorted(glob.glob(spec["glob"].rstrip("/") + STUB_SUFFIX)):
            path = stub[:-len(STUB_SUFFIX)]
            if path in reported or os.path.lexists(path):
                continue
            reported.add(path)
            out.append({"path": path, "status": "archived", "unit_glob": spec["glob"], "layout": spec["layout"],
                        "archive": _read_json(stub) or {}})
    for path in known:
        if path not in reported and not os.path.lexists(path):
            out.append({"path": path, "status": "gone"})
    return {"records": out, "errors": errors, "seconds": round(time.time() - t0, 1), "host": os.uname()[1]}


# ------------------------------------------------------------------ prune

def _under(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip("/") + "/")


def _unit_spec(unit, params):
    """The unit spec whose glob matches this unit path, or None."""
    for spec in params["units"]:
        if os.path.abspath(unit) in [os.path.abspath(p) for p in glob.glob(spec["glob"])]:
            return spec
    return None


def _check_action(a, params):
    """None if action `a` may run, else the reason it may not. Re-checked on the cluster right before deleting:
      * the unit matches a configured unit glob, and every target is inside it and not a symlink;
      * the unit's fingerprint still equals the plan's, so nothing written since the review is deleted;
      * drop_resume / drop_partial only touch the step's resume (and, for partial, weights) role paths;
      * drop_resume needs the step to stay loadable (weights remain);
      * drop_resume / delete_step never take the unit's newest resumable step (its resume point) unless the plan
        marked the action drops_resume_point;
      * drop_partial only touches a step that is still partial.
    """
    unit = os.path.abspath(a["unit"])
    spec = _unit_spec(unit, params)
    if spec is None:
        return "%s does not match a configured unit glob" % unit
    layout = params["layouts"][spec["layout"]]
    if fingerprint(unit, layout) != a["fingerprint"]:
        return "unit changed since the plan was made (fingerprint mismatch); rescan and re-plan"
    kind = a["action"]
    if kind == "delete_unit":
        return None if os.path.abspath(a["path"]) == unit else "delete_unit path must be the unit itself"
    if kind not in ("delete_step", "drop_resume", "drop_partial"):
        return "unknown action %r" % kind
    steps = dict(list_steps(unit, layout))
    step_dir = steps.get(int(a["step"]))
    if not step_dir or os.path.islink(step_dir) or not _under(step_dir, unit):
        return "step %s missing, a symlink, or outside the unit" % a["step"]
    resumable = [s for s, p in steps.items() if classify_step(p, layout)["resumable"]]
    newest = max(resumable) if resumable else None
    if kind in ("delete_step", "drop_resume") and int(a["step"]) == newest and not a.get("drops_resume_point"):
        return "step %s is the newest resumable checkpoint (the resume point); not marked drops_resume_point" % a["step"]
    if os.path.abspath(a["path"]) != unit:
        return "%s path must be its unit (the agent resolves the step dir)" % kind
    if kind == "delete_step":
        a["paths"] = [step_dir]
        return None
    c = classify_step(step_dir, layout)
    if kind == "drop_resume":
        if not c["loadable"]:
            return "step %s has no weights: dropping its resume files would leave no model" % a["step"]
        paths = resume_paths(step_dir, layout)
    else:
        if not c["partial"]:
            return "step %s is not partial (now complete or empty)" % a["step"]
        paths = resume_paths(step_dir, layout)
    for p in paths:
        if os.path.islink(p) or not _under(p, step_dir):
            return "%s is a symlink or outside the step dir" % p
    a["paths"] = paths
    return None


def _rm(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def do_prune(params):
    results = []
    apply = bool(params.get("apply"))
    # unit -> its fingerprint right after THIS prune's last deletion in it: later actions on the same unit must
    # expect the post-deletion value. Only our own deletions are carried forward.
    own_fp = {}
    for a in params["actions"]:
        res = {"id": a["id"], "action": a["action"], "path": a.get("path")}
        unit = os.path.abspath(a["unit"])
        if unit in own_fp:
            a = dict(a, fingerprint=own_fp[unit])
        reason = _check_action(a, params)
        if reason:
            res.update(ok=False, error=reason)
            results.append(res)
            continue
        # only delete_unit deletes a["path"] itself; step actions delete exactly what _check_action resolved
        targets = [a["path"]] if a["action"] == "delete_unit" else list(a.get("paths") or [])
        res["paths"] = targets
        res["bytes"] = sum(tree_bytes(p) for p in targets)
        if not apply:
            res.update(ok=True, dry_run=True)
            results.append(res)
            continue
        try:
            for p in targets:
                if os.path.lexists(p):
                    _rm(p)
            res.update(ok=True)
        except Exception as e:
            res.update(ok=False, error=repr(e))
            results.append(res)
            continue
        spec = _unit_spec(unit, params)
        if spec is not None and os.path.isdir(unit):
            try:
                own_fp[unit] = fingerprint(unit, params["layouts"][spec["layout"]])
            except Exception as e:  # later actions then mismatch and are refused: the safe outcome
                own_fp.pop(unit, None)
                res["warning"] = "deleted, but the fingerprint refresh failed: %r" % (e,)
        results.append(res)
    return {"results": results, "host": os.uname()[1]}


# ------------------------------------------------------------------ promote

def ttl_link(unit, ttl_prefixes):
    """The deepest of `unit` and its ancestors that is a symlink resolving into a TTL prefix, or None."""
    p = os.path.abspath(unit)
    while p not in ("/", ""):
        if os.path.islink(p) and _storage(os.path.realpath(p), ttl_prefixes) == "ttl":
            return p
        p = os.path.dirname(p)
    return None


def _static_prefix(pattern):
    """The part of a glob before its first wildcard component: /a/b/*/c -> /a/b."""
    out = []
    for part in pattern.split("/"):
        if any(ch in part for ch in "*?["):
            break
        out.append(part)
    return "/".join(out)


def _excluded(rel, patterns):
    import fnmatch
    return any(fnmatch.fnmatch(rel, pat) for pat in patterns or [])


def _plan_copy(src, link, exclude):
    """Walk the real TTL dir `src`. Returns (dirs, files, links, excluded) as paths relative to src; excluded dirs and
    files are not descended. Symlinks are kept as symlinks; an absolute one into src is re-aimed at the same place
    under `link` (the permanent name), so it does not keep pointing at the TTL copy."""
    dirs, files, links, excl = [], [], [], []
    for root, dnames, fnames in os.walk(src):
        rel_root = os.path.relpath(root, src)
        rel_root = "" if rel_root == "." else rel_root
        keep_d = []
        for d in sorted(dnames):
            rel = os.path.join(rel_root, d)
            full = os.path.join(root, d)
            if os.path.islink(full):
                links.append(rel)
            elif _excluded(rel, exclude):
                excl.append(rel)
            else:
                dirs.append(rel)
                keep_d.append(d)
        dnames[:] = keep_d
        for f in sorted(fnames):
            rel = os.path.join(rel_root, f)
            full = os.path.join(root, f)
            if os.path.islink(full):
                links.append(rel)
            elif _excluded(rel, exclude):
                excl.append(rel)
            else:
                files.append(rel)
    return dirs, files, links, excl


def _retarget(target, src, link):
    if os.path.isabs(target) and (target == src or target.startswith(src.rstrip("/") + "/")):
        return link + target[len(src):]
    return target


def _du_bytes(path):
    import subprocess
    p = subprocess.run(["du", "-s", "--block-size=1", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       universal_newlines=True)
    try:
        return int(p.stdout.split()[0])
    except (IndexError, ValueError):
        return None


def do_promote(params):
    """Copy a TTL unit into permanent space and replace its symlink with the copy. Guards (all re-checked here):
      * the unit matches a configured unit glob; the link (unit or ancestor) is under that glob's static prefix and
        is not the prefix itself, and resolves into a TTL prefix;
      * nothing under it was modified in the last `min_idle_s` seconds (a running job may still be writing);
      * the permanent quota has room: du of `quota_path` + the copy <= quota_gib - headroom_gib (if configured);
      * after the copy, file count and byte total match the source before anything is swapped.
    Excluded paths (`exclude` globs, relative to the link) are not copied; a symlink to their TTL copy takes their
    place, so they work until they expire."""
    unit = os.path.abspath(params["unit"])
    res = {"unit": unit, "host": os.uname()[1]}
    spec = _unit_spec(unit, params)
    if spec is None:   # a dir that `demote` moved (matches demote_globs): promoted back like a unit
        g = next((g for g in params.get("demote_globs") or [] if _glob_member(unit, [g])), None)
        spec = {"glob": g} if g else None
    if spec is None:
        return dict(res, ok=False, error="%s does not match a configured unit glob or demote_globs" % unit)
    link = ttl_link(unit, params.get("ttl_prefixes"))
    if link is None:
        real = os.path.realpath(unit)
        if os.path.isdir(unit) and _storage(real, params.get("ttl_prefixes")) == "permanent":
            return dict(res, ok=True, noop=True, message="already in permanent storage: %s" % real)
        return dict(res, ok=False, error="no symlink into TTL found at or above %s" % unit)
    prefix = _static_prefix(spec["glob"]).rstrip("/")
    if not link.startswith(prefix + "/"):
        return dict(res, ok=False, error="link %s is not below the unit glob's prefix %s" % (link, prefix))
    src = os.path.realpath(link)
    if not os.path.isdir(src):
        return dict(res, ok=False, error="%s -> %s: target missing (TTL expired?)" % (link, src))
    exclude = params.get("exclude") or []
    dirs, files, links, excl = _plan_copy(src, link, exclude)
    nbytes = sum(os.lstat(os.path.join(src, f)).st_size for f in files)
    newest = max([os.lstat(os.path.join(src, f)).st_mtime for f in files] or [0])
    tmp = link + ".promote-tmp"
    res.update(link=link, src=src, tmp=tmp, n_files=len(files), n_links=len(links), bytes=nbytes,
               excluded=excl, excluded_bytes=sum(tree_bytes(os.path.join(src, e)) for e in excl),
               newest_mtime=int(newest))
    idle = time.time() - newest
    if idle < float(params.get("min_idle_s", 1800)):
        return dict(res, ok=False, error="a file under %s was modified %.0f s ago (still being written?)" % (src, idle))
    q = params.get("quota") or {}
    if q.get("path") and q.get("gib"):
        used = _du_bytes(q["path"])
        res["quota_used_bytes"] = used
        if used is None:
            return dict(res, ok=False, error="could not du %s for the quota check" % q["path"])
        limit = (float(q["gib"]) - float(q.get("headroom_gib", 50))) * 1024 ** 3
        if used + nbytes > limit:
            return dict(res, ok=False, error="permanent quota: %.0f GiB used + %.0f GiB copy > %.0f GiB allowed "
                        "(%s GiB cap - %s headroom)" % (used / 1024 ** 3, nbytes / 1024 ** 3, limit / 1024 ** 3,
                                                       q["gib"], q.get("headroom_gib", 50)))
    if not params.get("apply"):
        return dict(res, ok=True, dry_run=True)
    if os.path.lexists(tmp):
        if os.path.islink(tmp) or not os.path.isdir(tmp):
            return dict(res, ok=False, error="%s exists and is not a dir left by an earlier promote" % tmp)
        shutil.rmtree(tmp)   # our own leftover from an interrupted copy
    os.mkdir(tmp)
    for d in dirs:
        os.makedirs(os.path.join(tmp, d), exist_ok=True)
    for f in files:   # a real byte copy into permanent space (not a hardlink or rename)
        shutil.copy2(os.path.join(src, f), os.path.join(tmp, f), follow_symlinks=False)
    for l in links:
        os.symlink(_retarget(os.readlink(os.path.join(src, l)), src, link), os.path.join(tmp, l))
    for e in excl:
        os.symlink(os.path.join(src, e), os.path.join(tmp, e))
    for d in [""] + dirs:   # copy2 does not keep dir mtimes
        try:
            shutil.copystat(os.path.join(src, d), os.path.join(tmp, d), follow_symlinks=False)
        except OSError:
            pass
    got = sum(os.lstat(os.path.join(tmp, f)).st_size for f in files if os.path.isfile(os.path.join(tmp, f)))
    n_got = sum(1 for f in files if os.path.isfile(os.path.join(tmp, f)) and not os.path.islink(os.path.join(tmp, f)))
    if got != nbytes or n_got != len(files):
        return dict(res, ok=False, error="verify failed: copied %d files / %d bytes, expected %d / %d; %s left for "
                    "inspection, symlink untouched" % (n_got, got, len(files), nbytes, tmp))
    with open(os.path.join(tmp, ".promoted.json"), "w") as fh:
        json.dump({"from": src, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "bytes": nbytes, "n_files": len(files),
                   "excluded": excl, "reason": params.get("reason", "")}, fh, indent=1)
    old = link + ".ttl-link"
    if os.path.lexists(old):
        os.remove(old) if os.path.islink(old) else None
    os.rename(link, old)          # the symlink itself (a dir cannot be renamed over a symlink)
    try:
        os.rename(tmp, link)
    except OSError as e:
        os.rename(old, link)
        return dict(res, ok=False, error="swap failed (%r); symlink restored, copy left at %s" % (e, tmp))
    os.remove(old)
    try:
        with open(os.path.join(src, ".promoted_to"), "w") as fh:
            fh.write(link + "\n")   # mark the TTL original as a stale copy
    except OSError:
        pass
    return dict(res, ok=True, promoted=True)


# ------------------------------------------------------------------ demote

def _live_job_mentions(rel, path):
    """Live (pending/running/suspended) slurm jobs of this user whose submit line names `path` or `rel` as a whole
    path component run. Best effort: [] when sacct is missing. A job that derives the path inside its script is not
    seen, which is why demote leaves a symlink at the old path (reads keep working until the TTL copy expires)."""
    import subprocess
    try:
        p = subprocess.run(["sacct", "-X", "-n", "-P", "-s", "PD,R,RQ,S,CF", "-o", "JobID,SubmitLine%20000"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return []
    pat = re.compile(r"(?:^|[\s=:'\"/])(?:%s|%s)(?![A-Za-z0-9_.-])" % (re.escape(path.lstrip("/")), re.escape(rel)))
    hits = []
    for line in p.stdout.splitlines():
        jid, _, sub = line.partition("|")
        if pat.search(sub):
            hits.append(jid)
    return hits


def _glob_member(path, globs):
    return any(os.path.abspath(path) in [os.path.abspath(p) for p in glob.glob(g)] for g in globs or [])


def do_demote(params):
    """Move a permanent dir into TTL space and leave a symlink at its old path (the reverse of promote). Guards:
      * the dir matches a configured unit glob or a `demote_globs` glob, lies under `perm_root`, is a real dir (not
        a symlink) and resolves to permanent storage;
      * the TTL destination (`ttl_root` + the path relative to `perm_root`) does not exist yet;
      * nothing under it was modified in the last `min_idle_s` seconds; no live slurm job names it (best effort);
      * the TTL cap has room (`ttl_quota`, du), if configured;
      * the copy matches the source in file count and bytes before anything is swapped; the original is removed
        only after the symlink is in place."""
    path = os.path.abspath(params["path"])
    res = {"path": path, "host": os.uname()[1]}
    perm_root = os.path.abspath(params["perm_root"]).rstrip("/")
    ttl_root = os.path.abspath(params["ttl_root"]).rstrip("/")
    if os.path.islink(path):
        real = os.path.realpath(path)
        if _storage(real, params.get("ttl_prefixes")) == "ttl" and os.path.isdir(real):
            return dict(res, ok=True, noop=True, message="already in TTL: %s -> %s" % (path, real))
        return dict(res, ok=False, error="%s is a symlink (-> %s), not a permanent dir" % (path, real))
    if not os.path.isdir(path):
        return dict(res, ok=False, error="%s is not a directory" % path)
    if not path.startswith(perm_root + "/"):
        return dict(res, ok=False, error="%s is not under perm_root %s" % (path, perm_root))
    if _storage(os.path.realpath(path), params.get("ttl_prefixes")) != "permanent":
        return dict(res, ok=False, error="%s resolves into TTL already (a symlinked ancestor)" % path)
    if _unit_spec(path, params) is None and not _glob_member(path, params.get("demote_globs")):
        return dict(res, ok=False, error="%s matches no unit glob and no demote_globs glob" % path)
    rel = path[len(perm_root) + 1:]
    dest = ttl_root + "/" + rel
    tmp = dest + ".demote-tmp"
    dirs, files, links, _ = _plan_copy(path, dest, [])
    nbytes = sum(os.lstat(os.path.join(path, f)).st_size for f in files)
    newest = max([os.lstat(os.path.join(path, f)).st_mtime for f in files] or [0])
    res.update(rel=rel, dest=dest, n_files=len(files), n_links=len(links), bytes=nbytes, newest_mtime=int(newest),
               disk_bytes=tree_bytes(path))
    if os.path.lexists(dest):
        return dict(res, ok=False, error="TTL destination %s already exists" % dest)
    idle = time.time() - newest
    if idle < float(params.get("min_idle_s", 1800)):
        return dict(res, ok=False, error="a file under %s was modified %.0f s ago (still being written?)" % (path, idle))
    jobs = _live_job_mentions(rel, path)
    if jobs:
        return dict(res, ok=False, error="live slurm jobs name it: %s" % ",".join(jobs), jobs=jobs)
    q = params.get("ttl_quota") or {}
    if q.get("path") and q.get("gib"):
        used = _du_bytes(q["path"])
        res["ttl_used_bytes"] = used
        if used is None:
            return dict(res, ok=False, error="could not du %s for the TTL quota check" % q["path"])
        limit = (float(q["gib"]) - float(q.get("headroom_gib", 200))) * 1024 ** 3
        if used + nbytes > limit:
            return dict(res, ok=False, error="TTL cap: %.0f GiB used + %.0f GiB > %.0f GiB allowed"
                        % (used / 1024 ** 3, nbytes / 1024 ** 3, limit / 1024 ** 3))
    if not params.get("apply"):
        return dict(res, ok=True, dry_run=True)
    if os.path.lexists(tmp):
        if os.path.islink(tmp) or not os.path.isdir(tmp):
            return dict(res, ok=False, error="%s exists and is not a dir left by an earlier demote" % tmp)
        shutil.rmtree(tmp)   # our own leftover from an interrupted copy
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.mkdir(tmp)
    for d in dirs:
        os.makedirs(os.path.join(tmp, d), exist_ok=True)
    for f in files:
        shutil.copy2(os.path.join(path, f), os.path.join(tmp, f), follow_symlinks=False)
    for l in links:   # kept verbatim: absolute links into `path` still resolve through the new symlink
        os.symlink(os.readlink(os.path.join(path, l)), os.path.join(tmp, l))
    for d in [""] + dirs:
        try:
            shutil.copystat(os.path.join(path, d), os.path.join(tmp, d), follow_symlinks=False)
        except OSError:
            pass
    got = sum(os.lstat(os.path.join(tmp, f)).st_size for f in files if os.path.isfile(os.path.join(tmp, f)))
    n_got = sum(1 for f in files if os.path.isfile(os.path.join(tmp, f)) and not os.path.islink(os.path.join(tmp, f)))
    if got != nbytes or n_got != len(files):
        return dict(res, ok=False, error="verify failed: copied %d files / %d bytes, expected %d / %d; %s left for "
                    "inspection, original untouched" % (n_got, got, len(files), nbytes, tmp))
    if max([os.lstat(os.path.join(path, f)).st_mtime for f in files] or [0]) != newest:
        return dict(res, ok=False, error="%s changed during the copy; %s left, original untouched" % (path, tmp))
    with open(os.path.join(tmp, ".demoted.json"), "w") as fh:
        json.dump({"from": path, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "bytes": nbytes, "n_files": len(files),
                   "reason": params.get("reason", "")}, fh, indent=1)
    os.rename(tmp, dest)
    old = path + ".demote-old"
    if os.path.lexists(old):
        return dict(res, ok=False, error="%s exists; TTL copy at %s, original untouched" % (old, dest))
    os.rename(path, old)
    try:
        os.symlink(dest, path)
    except OSError as e:
        os.rename(old, path)
        return dict(res, ok=False, error="symlink failed (%r); original restored, TTL copy at %s" % (e, dest))
    shutil.rmtree(old)
    return dict(res, ok=True, demoted=True)


# ------------------------------------------------------------------ archive / restore
#
# archive: one tar per target dir on an archive filesystem (often mounted on login nodes only, with a file-count quota), a
# stub `<path>.ARCHIVED.json` where the dir was, a line in `<archive_root>/kit-archive-index.jsonl`, then the dir is
# deleted. Tens of GB take long, so `archive` (apply) only re-checks the guards and starts a detached worker
# (`archive_run`) that runs the jobs one after another; its state lives in ~/.kit-storage/archive-jobs/<job>/state.json
# and `archive_status` reads it. A re-run of a failed or killed job resumes: a tar it already wrote and hashed is
# re-verified instead of rewritten.

STUB_SUFFIX = ".ARCHIVED.json"
INDEX_NAME = "kit-archive-index.jsonl"
JOBS_DIR = "~/.kit-storage/archive-jobs"
CHUNK = 8 * 1024 * 1024
# 1 MiB tar records. With tar's default 10 KiB, extracting onto network storage mounted `sync` can be tens of
# times slower: every small write is a round trip.
TAR_BLOCKING = ["-b", "2048"]


def _job_dir(path, kind):
    path = os.path.abspath(path).rstrip("/")
    h = hashlib.sha1(path.encode()).hexdigest()[:10]
    return os.path.join(os.path.expanduser(JOBS_DIR), "%s-%s-%s" % (kind, os.path.basename(path), h))


def _read_json(p, default=None):
    try:
        with open(p) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, p)


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _job_alive(st):
    """The job's worker process is still running (pid alive and its cmdline names the worker script)."""
    pid, worker = (st or {}).get("pid"), (st or {}).get("worker")
    if not pid or not worker:
        return False
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as fh:
            return worker.encode() in fh.read()
    except (OSError, ValueError):
        return False


def _job_state(job):
    st = _read_json(os.path.join(job, "state.json"))
    if st is None:
        return None
    if st.get("status") in ("queued", "running") and not _job_alive(st):
        st = dict(st, status="dead", error=st.get("error") or "worker gone (killed, node restart?); re-run to resume")
    return st


def _list_tree(path):
    """Regular files {rel: size}, symlinks {rel: target}, dirs, other (fifos, sockets), newest file mtime, bytes."""
    import stat as stat_mod
    files, links, dirs, other = {}, {}, [], []
    newest, nbytes = 0, 0
    for root, dnames, fnames in os.walk(path):
        rel_root = os.path.relpath(root, path)
        rel_root = "" if rel_root == "." else rel_root
        for d in dnames:
            rel, full = os.path.join(rel_root, d), os.path.join(root, d)
            if os.path.islink(full):
                links[rel] = os.readlink(full)
            else:
                dirs.append(rel)
        for f in fnames:
            rel, full = os.path.join(rel_root, f), os.path.join(root, f)
            st = os.lstat(full)
            if stat_mod.S_ISLNK(st.st_mode):
                links[rel] = os.readlink(full)
            elif stat_mod.S_ISREG(st.st_mode):
                files[rel] = st.st_size
                nbytes += st.st_size
                newest = max(newest, st.st_mtime)
            else:
                other.append(rel)
    return {"files": files, "links": links, "dirs": sorted(dirs), "other": other, "newest": newest, "bytes": nbytes}


def _archive_dest(path, params):
    src_root = os.path.abspath(params["src_root"]).rstrip("/")
    root = os.path.abspath(params["archive_root"]).rstrip("/")
    rel = path[len(src_root) + 1:]
    return rel, root + "/" + rel + (".tar.zst" if params.get("compress") == "zstd" else ".tar")


def _restore_cmd(tar, path):
    z = "-I zstd " if tar.endswith(".zst") else ""
    return "tar %s-b 2048 -xf %s -C %s" % (z, tar, os.path.dirname(path))


def _mounted(root):
    """The nearest existing ancestor of `root` is more than / (so the archive filesystem is mounted on this host)."""
    p = os.path.abspath(root)
    while not os.path.isdir(p):
        p = os.path.dirname(p)
    return p not in ("/", "")


def _count_entries(path):
    n = 0
    for _, dnames, fnames in os.walk(path):
        n += len(dnames) + len(fnames)
    return n


def _archive_check(item, params):
    """Guards for one target, without side effects. ok + noop when it is archived already or its job is running."""
    path = os.path.abspath(item["path"]).rstrip("/")
    res = {"path": path, "target": item.get("target", path), "job": _job_dir(path, "archive")}
    st = _job_state(res["job"])
    if st and st.get("status") in ("queued", "running"):
        return dict(res, ok=True, noop=True, message="archive job %s (phase %s)" % (st["status"], st.get("phase")),
                    state=st)
    stub = _read_json(path + STUB_SUFFIX)
    if not os.path.lexists(path):
        if stub:
            return dict(res, ok=True, noop=True, message="archived already: %s" % stub.get("tar"), stub=stub)
        return dict(res, ok=False, error="%s does not exist" % path)
    if os.path.islink(path):
        return dict(res, ok=False, error="%s is a symlink (-> %s): archive the real dir" % (path, os.path.realpath(path)))
    if not os.path.isdir(path):
        return dict(res, ok=False, error="%s is not a directory" % path)
    src_root = os.path.abspath(params["src_root"]).rstrip("/")
    if not path.startswith(src_root + "/"):
        return dict(res, ok=False, error="%s is not under the archive source root %s" % (path, src_root))
    if _unit_spec(path, params) is None and not _glob_member(path, params.get("archive_globs")):
        return dict(res, ok=False, error="%s matches no unit glob and no archive_globs glob" % path)
    if not _mounted(params["archive_root"]):
        return dict(res, ok=False, error="archive root %s is not mounted on %s (archive filesystems are often login-node only)"
                    % (params["archive_root"], os.uname()[1]))
    if params.get("compress") == "zstd" and not shutil.which("zstd"):
        return dict(res, ok=False, error="archive_compress: zstd, but no zstd on %s" % os.uname()[1])
    rel, tar = _archive_dest(path, params)
    tree = _list_tree(path)
    res.update(rel=rel, tar=tar, n_files=len(tree["files"]), n_links=len(tree["links"]), n_dirs=len(tree["dirs"]),
               bytes=tree["bytes"], disk_bytes=tree_bytes(path), newest_mtime=int(tree["newest"]),
               restore=_restore_cmd(tar, path))
    if tree["other"]:
        return dict(res, ok=False, error="special files (fifo/socket/device) inside: %s" % tree["other"][:3])
    ours = bool(st and st.get("status") != "done" and st.get("tar") == tar and st.get("sha256"))   # a tar this job wrote and hashed: resume
    if os.path.lexists(tar) and not ours:
        return dict(res, ok=False, error="destination %s already exists" % tar)
    if os.path.lexists(path + STUB_SUFFIX) and not ours:
        return dict(res, ok=False, error="%s exists but %s is still there: inspect by hand" % (path + STUB_SUFFIX, path))
    idle = time.time() - tree["newest"]
    if tree["files"] and idle < float(params.get("min_idle_s", 1800)):
        return dict(res, ok=False, error="a file under %s was modified %.0f s ago (still being written?)" % (path, idle))
    jobs = _live_job_mentions(rel, path)
    if jobs:
        return dict(res, ok=False, error="live slurm jobs name it: %s" % ",".join(jobs), jobs=jobs)
    return dict(res, ok=True, resume=ours, prior_state=st)


def _quota_check(todo, params):
    """None, or why the archive quota (bytes: du; files: entries under quota.path) cannot take `todo`."""
    q = params.get("quota") or {}
    if not q.get("path") or not os.path.isdir(q["path"]):
        return None if not q.get("path") else "archive quota path %s missing" % q["path"]
    new_bytes = sum(r["bytes"] + 1024 * (r["n_files"] + r["n_dirs"] + r["n_links"] + 1) for r in todo
                    if not r.get("resume"))
    new_files = sum(1 for r in todo if not r.get("resume"))
    if not new_files:
        return None   # only resumed jobs: their tars are written already
    out = {}
    if q.get("gib"):
        used = _du_bytes(q["path"])
        if used is None:
            return "could not du %s for the archive quota check" % q["path"]
        limit = (float(q["gib"]) - float(q.get("headroom_gib", 100))) * 1024 ** 3
        out["used_bytes"] = used
        if used + new_bytes > limit:
            return "archive quota: %.0f GiB used + %.0f GiB > %.0f GiB allowed (%s cap - %s headroom)" % (
                used / 1024 ** 3, new_bytes / 1024 ** 3, limit / 1024 ** 3, q["gib"], q.get("headroom_gib", 100))
    if q.get("max_files"):
        n = _count_entries(q["path"])
        limit = int(q["max_files"]) - int(q.get("files_headroom", 500))
        out["used_files"] = n
        if n + new_files > limit:
            return "archive file quota: %d entries + %d tars > %d allowed" % (n, new_files, limit)
    params["_quota_used"] = out
    return None


def _launch_worker(jobs, params):
    """Start one detached worker (new session, output to a log) that runs `jobs` in order."""
    import subprocess
    base = os.path.expanduser(JOBS_DIR)
    os.makedirs(base, exist_ok=True)
    tag = "%s-%d" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid())
    worker = os.path.join(base, "kit-archive-worker-%s.py" % tag)
    log = os.path.join(base, "kit-archive-worker-%s.log" % tag)
    with open(worker, "w") as fh:
        fh.write(params["agent_src"] + "\n\nmain(json.loads(%r))\n" % json.dumps({"op": "archive_run", "jobs": jobs}))
    for j in jobs:
        st = _read_json(os.path.join(j, "state.json")) or {}
        st.update(status="queued", worker=worker, log=log, queued_at=_now_iso(), error=None)
        _write_json(os.path.join(j, "state.json"), st)
    with open(log, "a") as out, open(os.devnull) as devnull:
        p = subprocess.Popen([sys.executable, worker], stdin=devnull, stdout=out, stderr=subprocess.STDOUT,
                             start_new_session=True, close_fds=True)
    for j in jobs:
        st = _read_json(os.path.join(j, "state.json"))
        st["pid"] = p.pid
        _write_json(os.path.join(j, "state.json"), st)
    return {"worker": worker, "log": log, "pid": p.pid}


def _new_job(kind, path, job_params, prior):
    job = _job_dir(path, kind)
    os.makedirs(job, exist_ok=True)
    _write_json(os.path.join(job, "params.json"), job_params)
    st = {"kind": kind, "path": path, "tar": job_params.get("tar"), "created": _now_iso()}
    if prior and prior.get("status") != "done" and prior.get("tar") == job_params.get("tar"):   # keep what a killed run already finished
        st.update({k: prior[k] for k in ("sha256", "phase", "indexed") if prior.get(k)})
    _write_json(os.path.join(job, "state.json"), st)
    return job


def do_archive(params):
    """Dry run (default): guards + sizes per item. apply: start a detached worker for the items that pass."""
    results = [_archive_check(it, params) for it in params["items"]]
    for r, it in zip(results, params["items"]):
        r["reason"] = it.get("reason", "")
    todo = [r for r in results if r.get("ok") and not r.get("noop")]
    err = _quota_check(todo, params) if todo else None
    for r in todo:
        if err:
            r.update(ok=False, error=err)
    out = {"results": results, "host": os.uname()[1], "quota_used": params.get("_quota_used")}
    todo = [r for r in results if r.get("ok") and not r.get("noop")]
    if not params.get("apply") or not todo:
        return out
    jobs = []
    for r, it in zip(results, params["items"]):
        if not (r.get("ok") and not r.get("noop")):
            continue
        jp = {"kind": "archive", "path": r["path"], "tar": r["tar"], "target": r["target"], "reason": it.get("reason", ""),
              "unit_id": it.get("unit_id", ""), "compress": params.get("compress") or "none",
              "archive_root": os.path.abspath(params["archive_root"]).rstrip("/"), "min_idle_s": params.get("min_idle_s")}
        jobs.append(_new_job("archive", r["path"], jp, r.get("prior_state")))
        r["started"] = True
    out["worker"] = _launch_worker(jobs, params)
    return out


class _HashReader(object):
    def __init__(self, fh, h):
        self.fh, self.h, self.n = fh, h, 0

    def read(self, n=-1):
        b = self.fh.read(n)
        self.h.update(b)
        self.n += len(b)
        return b


def _write_tar(path, out, compress):
    """tar the dir `path` (members `<name>/...`) into `out`, hashing the bytes as they are written."""
    import subprocess
    parent, name = os.path.split(path)
    tar = subprocess.Popen(["tar"] + TAR_BLOCKING + ["-cf", "-", "-C", parent, name], stdout=subprocess.PIPE)
    procs, stream = [tar], tar.stdout
    if compress == "zstd":
        z = subprocess.Popen(["zstd", "-T0", "-q", "-c"], stdin=tar.stdout, stdout=subprocess.PIPE)
        tar.stdout.close()
        procs.append(z)
        stream = z.stdout
    h, n = hashlib.sha256(), 0
    with open(out, "wb") as fh:
        while True:
            b = stream.read(CHUNK)
            if not b:
                break
            h.update(b)
            fh.write(b)
            n += len(b)
        fh.flush()
        os.fsync(fh.fileno())
    rcs = [p.wait() for p in procs]
    if any(rcs):
        raise RuntimeError("tar/zstd exited %s (rc 1 = a file changed while it was read)" % rcs)
    return h.hexdigest(), n


def _verify_tar(tar_path, tree, name, compress):
    """Read the tar back from disk: sha256 of its bytes, and its members vs the source listing. -> (sha, problems)."""
    import subprocess
    import tarfile
    h = hashlib.sha256()
    if compress == "zstd":
        with open(tar_path, "rb") as fh:
            for b in iter(lambda: fh.read(CHUNK), b""):
                h.update(b)
        proc = subprocess.Popen(["zstd", "-dc", "-q", tar_path], stdout=subprocess.PIPE)
        stream, fh = proc.stdout, None
    else:
        proc, fh = None, open(tar_path, "rb")
        stream = _HashReader(fh, h)
    files, links, dirs, extra = {}, {}, set(), []
    prefix = name + "/"
    try:
        tf = tarfile.open(fileobj=stream, mode="r|")
        for m in tf:
            n = m.name.rstrip("/")
            if n == name:
                rel = ""
            elif n.startswith(prefix):
                rel = n[len(prefix):]
            else:
                extra.append(n)
                continue
            if m.isdir():
                dirs.add(rel)
            elif m.issym():
                links[rel] = m.linkname
            elif m.islnk():   # hardlink to a file stored earlier in the tar
                files[rel] = tree["files"].get(rel, -1)
            elif m.isfile():
                files[rel] = m.size
            else:
                extra.append(n)
        tf.close()
        for b in iter(lambda: stream.read(CHUNK), b""):   # the record padding after the end marker
            pass
    finally:
        if fh is not None:
            fh.close()
        if proc is not None:
            proc.stdout.close()
            if proc.wait():
                extra.append("zstd -dc exited %s" % proc.returncode)
    problems = list(extra[:5])
    if files != tree["files"]:
        miss = sorted(set(tree["files"]) - set(files))
        more = sorted(set(files) - set(tree["files"]))
        size = sorted(k for k in set(files) & set(tree["files"]) if files[k] != tree["files"][k])
        problems.append("files differ: missing %s, extra %s, size %s" % (miss[:3], more[:3], size[:3]))
    if links != tree["links"]:
        problems.append("symlinks differ")
    if not set(tree["dirs"]) <= dirs:
        problems.append("dirs missing: %s" % sorted(set(tree["dirs"]) - dirs)[:3])
    return h.hexdigest(), problems


def _archive_one(job, p, st, save):
    path, tar = p["path"], p["tar"]
    partial = tar + ".partial"
    if st.get("phase") == "delete" and os.path.lexists(path + STUB_SUFFIX):   # killed while deleting: finish it
        shutil.rmtree(path, ignore_errors=True)
        return save(status="done", phase="done", finished=_now_iso(), result=_read_json(path + STUB_SUFFIX))
    tree = _list_tree(path)
    idle = time.time() - tree["newest"]
    if tree["files"] and idle < float(p.get("min_idle_s") or 0):
        raise RuntimeError("a file under %s was modified %.0f s ago" % (path, idle))
    if os.path.lexists(tar):
        if not st.get("sha256"):
            raise RuntimeError("%s exists and this job did not write it" % tar)
        sha_w = st["sha256"]
        target = tar
    else:
        save(phase="tar", tar_started=_now_iso())
        if os.path.lexists(partial):
            os.remove(partial)
        os.makedirs(os.path.dirname(tar), exist_ok=True)
        sha_w, n = _write_tar(path, partial, p.get("compress"))
        after = _list_tree(path)
        if after["files"] != tree["files"] or after["newest"] != tree["newest"]:
            os.remove(partial)
            raise RuntimeError("%s changed while it was tarred; tar removed, source untouched" % path)
        target = partial
    save(phase="verify")
    sha_r, problems = _verify_tar(target, tree, os.path.basename(path), p.get("compress"))
    if sha_r != sha_w:
        problems.append("sha256 on disk %s != written %s" % (sha_r, sha_w))
    if problems:
        raise RuntimeError("verify failed (%s left, source untouched): %s" % (target, "; ".join(problems)))
    if target == partial:
        os.rename(partial, tar)
    save(phase="verified", sha256=sha_w)
    stub = {"kit_storage": "archive", "target": p.get("target"), "unit_id": p.get("unit_id", ""), "path": path,
            "tar": tar, "sha256": sha_w, "tar_bytes": os.path.getsize(tar), "bytes": tree["bytes"],
            "n_files": len(tree["files"]), "n_links": len(tree["links"]), "n_dirs": len(tree["dirs"]),
            "compress": p.get("compress") or "none", "archived_at": _now_iso(), "host": os.uname()[1],
            "reason": p.get("reason", ""), "index": os.path.join(p["archive_root"], INDEX_NAME),
            "restore": _restore_cmd(tar, path)}
    _write_json(path + STUB_SUFFIX, stub)
    if not st.get("indexed"):
        with open(stub["index"], "a") as fh:
            fh.write(json.dumps(dict(stub, event="archive")) + "\n")
        save(indexed=True)
    save(phase="delete")
    shutil.rmtree(path)
    return save(status="done", phase="done", finished=_now_iso(), result=stub)


def _restore_one(job, p, st, save):
    path, tar = p["path"], p["tar"]
    parent, name = os.path.split(path)
    if os.path.lexists(path):
        raise RuntimeError("%s exists" % path)
    tmp = os.path.join(parent, "." + name + ".restore-tmp")
    if os.path.lexists(tmp):
        shutil.rmtree(tmp)   # our own leftover from a killed restore
    os.makedirs(tmp)
    save(phase="extract")
    import subprocess
    cmd = ["tar"] + (["-I", "zstd"] if tar.endswith(".zst") else []) + TAR_BLOCKING + ["-xf", tar, "-C", tmp]
    rc = subprocess.call(cmd)
    if rc:
        raise RuntimeError("%s exited %d; partial extract left in %s" % (" ".join(cmd), rc, tmp))
    got = _list_tree(os.path.join(tmp, name))
    stub = p.get("stub") or {}
    if stub.get("n_files") is not None and (len(got["files"]), got["bytes"]) != (stub["n_files"], stub["bytes"]):
        raise RuntimeError("extracted %d files / %d bytes, the archive record says %d / %d; left in %s" % (
            len(got["files"]), got["bytes"], stub["n_files"], stub["bytes"], tmp))
    os.rename(os.path.join(tmp, name), path)
    os.rmdir(tmp)
    rec = dict(stub, event="restore", restored_at=_now_iso(), path=path, tar=tar, host=os.uname()[1])
    if stub.get("index") and os.path.isdir(os.path.dirname(stub["index"])):
        with open(stub["index"], "a") as fh:
            fh.write(json.dumps(rec) + "\n")
    if os.path.lexists(path + STUB_SUFFIX):
        os.remove(path + STUB_SUFFIX)
    return save(status="done", phase="done", finished=_now_iso(), result=rec)


def do_archive_run(params):
    """The detached worker: run each job dir in order; every phase is written to its state.json."""
    for job in params["jobs"]:
        p = _read_json(os.path.join(job, "params.json"))
        st = _read_json(os.path.join(job, "state.json")) or {}

        def save(**kw):
            st.update(kw, updated=_now_iso())
            _write_json(os.path.join(job, "state.json"), st)
            return st
        save(status="running", started=_now_iso(), pid=os.getpid())
        print("%s %s %s -> %s" % (_now_iso(), p["kind"], p["path"], p["tar"]), flush=True)
        try:
            (_archive_one if p["kind"] == "archive" else _restore_one)(job, p, st, save)
            print("%s done" % _now_iso(), flush=True)
        except Exception as e:
            import traceback
            traceback.print_exc()
            save(status="failed", error=repr(e), finished=_now_iso())
    return {"ok": True}


def do_archive_status(params):
    """State of the archive/restore jobs for `paths` (all jobs when empty), plus the size of a tar being written."""
    base = os.path.expanduser(JOBS_DIR)
    if params.get("paths"):
        jobs = [_job_dir(p, params.get("kind", "archive")) for p in params["paths"]]
    else:
        jobs = sorted(os.path.join(base, d) for d in (os.listdir(base) if os.path.isdir(base) else [])
                      if os.path.isdir(os.path.join(base, d)))
    out = []
    for j in jobs:
        st = _job_state(j)
        if st is None:
            out.append({"job": j, "status": "none"})
            continue
        st = dict(st, job=j)
        part = (st.get("tar") or "") + ".partial"
        if st.get("status") == "running" and os.path.exists(part):
            st["partial_bytes"] = os.path.getsize(part)
        out.append(st)
    return {"jobs": out, "host": os.uname()[1]}


def do_restore(params):
    results = []
    for it in params["items"]:
        path = os.path.abspath(it["path"]).rstrip("/")
        job = _job_dir(path, "restore")
        res = {"path": path, "target": it.get("target", path), "job": job}
        stub = _read_json(path + STUB_SUFFIX) or it.get("record") or {}
        tar = stub.get("tar") or it.get("tar")
        res.update(tar=tar, bytes=stub.get("bytes"), n_files=stub.get("n_files"))
        st = _job_state(job)
        if st and st.get("status") in ("queued", "running"):
            results.append(dict(res, ok=True, noop=True, message="restore job %s" % st["status"], state=st))
        elif os.path.isdir(path) and not os.path.islink(path) and not os.path.lexists(path + STUB_SUFFIX):
            results.append(dict(res, ok=True, noop=True, message="%s is present (restored already?)" % path))
        elif os.path.lexists(path):
            results.append(dict(res, ok=False, error="%s exists" % path))
        elif not tar:
            results.append(dict(res, ok=False, error="no archive record for %s (stub gone; no tar given)" % path))
        elif not os.path.isfile(tar):
            results.append(dict(res, ok=False, error="tar %s not found on %s" % (tar, os.uname()[1])))
        else:
            res["restore"] = _restore_cmd(tar, path)
            results.append(dict(res, ok=True, stub=stub))
    out = {"results": results, "host": os.uname()[1]}
    todo = [r for r in results if r.get("ok") and not r.get("noop")]
    if params.get("apply") and todo:
        jobs = [_new_job("restore", r["path"], {"kind": "restore", "path": r["path"], "tar": r["tar"],
                                                 "stub": r["stub"]}, None) for r in todo]
        for r in todo:
            r["started"] = True
        out["worker"] = _launch_worker(jobs, params)
    return out


def main(params):
    op = params["op"]
    if op == "scan":
        result = do_scan(params)
    elif op == "prune":
        result = do_prune(params)
    elif op == "promote":
        result = do_promote(params)
    elif op == "demote":
        result = do_demote(params)
    elif op == "archive":
        result = do_archive(params)
    elif op == "archive_run":
        result = do_archive_run(params)
    elif op == "archive_status":
        result = do_archive_status(params)
    elif op == "restore":
        result = do_restore(params)
    else:
        raise SystemExit("unknown op %r" % op)
    sys.stdout.write("\n" + RESULT_MARKER + "\n" + json.dumps(result) + "\n")
    sys.stdout.flush()
