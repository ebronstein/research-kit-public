#!/usr/bin/env python3
"""Claude Code hook: keep side-worktree work from being forgotten.

One script for three events (dispatch on hook_event_name); logic lives in ~/bin/wt-ledger.

  Stop          in a side worktree with unsaved work (commits not in main, uncommitted
                edits, untracked files): show the user a one-line warning every reply;
                block Claude (make it report and ask merge/save/remove) the first time in
                a session, then at most once per BLOCK_EVERY_H hours.
  SessionStart  (startup only) add a <=7-line summary of OTHER branches/worktrees of
                this repo that hold work not in main.
  SessionEnd    log the session's worktree state and snapshot its unsaved files
                (wt-ledger backup) in case the worktree is deleted afterwards.

Never fails the session: any error exits 0 silently (logged to the state dir).
Docs: ~/docs/wt_ledger.md
"""
import json
import os
import sys
import time
import traceback
import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path

BLOCK_EVERY_H = 4
STATE = Path.home() / ".local/state/wt-ledger"


def load_ledger():
    sys.dont_write_bytecode = True  # else bin/__pycache__ appears and install.sh links it
    loader = SourceFileLoader("wt_ledger", str(Path.home() / "bin/wt-ledger"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("wt_ledger", loader))
    sys.modules["wt_ledger"] = mod      # dataclasses look their module up here
    loader.exec_module(mod)
    return mod


def here(L, cwd: str):
    top = L.git(cwd, "rev-parse", "--show-toplevel")
    repo = L.find_repo(Path(cwd))
    if not top or not repo:
        return None, None
    br = L.git(top, "symbolic-ref", "--short", "-q", "HEAD")
    return repo, L.worktree_entry(repo, Path(top), br, False)


def on_stop(L, inp):
    repo, e = here(L, inp.get("cwd") or os.getcwd())
    if not e or e.is_main or not e.needs_attention:
        return
    warn = f"⚠ {e.branch}: {e.short()} (wt-ledger)"
    sf = STATE / "stop" / f"{inp.get('session_id', 'unknown')}.json"
    try:
        last = json.loads(sf.read_text()).get("last_block", 0)
    except (OSError, ValueError):
        last = 0
    if inp.get("stop_hook_active") or time.time() - last < BLOCK_EVERY_H * 3600:
        print(json.dumps({"systemMessage": warn}))
        return
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_text(json.dumps({"last_block": time.time(), "path": e.path}))
    files = (e.dirty + e.untracked)[:4]
    reason = (
        f"[wt-ledger] This side worktree ({L.tilde(e.path)}, branch {e.branch}) has unsaved "
        f"work: {e.short()}" + (f" (e.g. {', '.join(files)})" if files else "") + ". "
        "If the task is still in progress, say so in one short line and stop. If it is done "
        "or at a checkpoint, in 2-4 lines tell the user what is unsaved and ask which to do: "
        f"commit, merge into {repo.main_branch} and push; copy untracked outputs to the main "
        f"checkout ({L.tilde(str(repo.main_wt))}); remove the worktree; or leave it. "
        "Do not act before the user answers. (Fires at most every "
        f"{BLOCK_EVERY_H}h per session.)")
    print(json.dumps({"decision": "block", "reason": reason, "systemMessage": warn}))


def on_session_start(L, inp):
    if inp.get("source", "startup") != "startup":
        return
    cwd = inp.get("cwd") or os.getcwd()
    repo = L.find_repo(Path(cwd))
    if not repo:
        return
    s = L.summary([repo], exclude=L.git(cwd, "rev-parse", "--show-toplevel") or None)
    if s:
        print(s)


def on_session_end(L, inp):
    repo, e = here(L, inp.get("cwd") or os.getcwd())
    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "session_id": inp.get("session_id"),
           "reason": inp.get("reason"), "cwd": inp.get("cwd"),
           "transcript": inp.get("transcript_path")}
    if e:
        rec.update(branch=e.branch, path=e.path, is_main=e.is_main, flags=e.flags,
                   state=e.short())
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "session_end.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
    if e and not e.is_main and e.needs_attention:
        L.backup([repo], only=e.path, prune=False)


def main():
    try:
        inp = json.load(sys.stdin)
    except ValueError:
        inp = {}
    ev = inp.get("hook_event_name", "")
    try:
        L = load_ledger()
        {"Stop": on_stop, "SessionStart": on_session_start,
         "SessionEnd": on_session_end}.get(ev, lambda *a: None)(L, inp)
    except Exception:
        STATE.mkdir(parents=True, exist_ok=True)
        with open(STATE / "hook_errors.log", "a") as f:
            f.write(f"{time.ctime()} {ev}\n{traceback.format_exc()}\n")
    sys.exit(0)


if __name__ == "__main__":
    main()
