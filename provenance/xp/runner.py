"""`xp run`: execute a command as a tracked run.

Cluster behavior:
- On slurm the run id ends in `-j<job id>`. A requeued job (preemption, `scontrol requeue`) finds that run dir and
  continues the same run as a new attempt. The command sees <PREFIX>_RUN_ATTEMPT and resumes from its own
  checkpoints.
- SIGTERM / SIGINT / SIGHUP (time limit, scancel, Ctrl-C) are forwarded to the command, which gets GRACE_S seconds
  to exit before it is killed, and the manifest is finalized.
- An sbatch script must `exec` the runner, or (several runs in sequence) call it through `xp_run` from
  xp_run.sh in this package, which forwards signals to it. Otherwise slurm kills it before it can finalize.
- A job killed without a signal leaves status "running" and a heartbeat that stops updating (`xp ls` shows it as
  stale). If the job is requeued, the next attempt marks the dead attempt "lost".
"""
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from .manifest import CODE_EXT, OUTPUT_HASH_LIMIT, ROOT, RUNS, artifact_info, environment, file_info, git, \
    git_state, is_model_dir, place, rel, save_dirty_state, write
from .settings import CLI, PKG, PREFIX, env as _env, hook

# Files the runner itself writes into the run dir; everything else there is an output.
BOOKKEEPING = {"manifest.json", "packages.txt", "packages_command.txt", "git.diff", "inputs.jsonl", "artifacts.jsonl",
               "heartbeat", ".pulled.json", "config.yaml", "args.jsonl", "moves.jsonl"}
SITE = Path(__file__).resolve().parent / "_site"  # sitecustomize that records argparse results (args.jsonl)
HEARTBEAT_S = 60
GRACE_S = 20  # slurm's KillWait is 30 s: leave time to finalize after the command exits
SIGNAL_STATUS = {signal.SIGTERM: "terminated", signal.SIGHUP: "terminated", signal.SIGINT: "interrupted"}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:36]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _slurm_suffix() -> str:
    if os.environ.get("SLURM_ARRAY_JOB_ID"):
        return f"-j{os.environ['SLURM_ARRAY_JOB_ID']}_{os.environ['SLURM_ARRAY_TASK_ID']}"
    return f"-j{os.environ['SLURM_JOB_ID']}" if os.environ.get("SLURM_JOB_ID") else ""


def _warn_if_not_execd() -> None:
    """In a batch job, slurm SIGKILLs the whole job as soon as the batch shell exits. On SIGTERM the shell exits at
    once, so the runner must *be* the batch process (`exec python -m <pkg>.provenance run ...`) to finalize."""
    if not os.environ.get("SLURM_JOB_ID") or os.environ.get("XP_SIGNALS_FORWARDED"):
        return
    try:
        parent = Path(f"/proc/{os.getppid()}/cmdline").read_bytes()
    except OSError:
        return
    if b"slurm_script" in parent:
        print("[xp] WARNING: not exec'd from the sbatch script; on time limit / scancel / requeue the manifest won't "
              f"be finalized. Use `exec {CLI} run ...`, or `xp_run` from {PKG.replace('.', '/')}/xp_run.sh.",
              file=sys.stderr)


def _tokens(cmd: list[str]) -> list[str]:
    return shlex.split(cmd[0]) if len(cmd) == 1 else list(cmd)


def _paths_in(cmd: list[str], dirs: bool = False) -> list[Path]:
    """Existing files named in the command (including `--flag=path`); with dirs=True, model/checkpoint/dataset dirs."""
    out = []
    for t in _tokens(cmd):
        for cand in (t, t.split("=", 1)[-1]):
            p = Path(cand) if Path(cand).is_absolute() else ROOT / cand
            if cand and not cand.startswith("-") and (is_model_dir(p) if dirs else p.is_file()):
                out.append(p.resolve())
                break
    return out


def _config_files(cmd: list[str]) -> list[Path]:
    return [Path(c) if Path(c).is_absolute() else ROOT / c for c in hook("config_args")(_tokens(cmd))[0]]


def _tracked(p: Path) -> bool:
    return p.is_relative_to(ROOT) and bool(git("ls-files", rel(p)))


def _new_run(cmd, name, purpose, inputs, params, g, suffix, group, tags) -> tuple[Path, dict]:
    run_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + slug(name) + suffix  # UTC on every host
    d = place(run_id, group)
    if g["dirty"]:
        save_dirty_state(g, d)
    # Code files named in the command that git doesn't track (throwaway scripts, scratchpad files): keep a copy.
    named = _paths_in(cmd)
    for p in named:
        if p.suffix in CODE_EXT and not _tracked(p):
            dst = d / "code" / p.name
            dst.parent.mkdir(exist_ok=True)
            shutil.copy2(p, dst)
    data_in = [p for p in named if p.suffix not in CODE_EXT] + _paths_in(cmd, dirs=True) + \
        [Path(x).resolve() for x in inputs]
    command = cmd[0] if len(cmd) == 1 else shlex.join(cmd)
    # Config files named in the command are code-like (YAML) but may be untracked scratch files: keep a copy.
    for p in _config_files(cmd):
        if p.is_file() and not _tracked(p):
            dst = d / "code" / p.name
            dst.parent.mkdir(exist_ok=True)
            shutil.copy2(p, dst)
    m = {"run_id": run_id, "name": name, "purpose": purpose, "group": group, "tags": tags, "status": "running",
         "command": command, "shell": len(cmd) == 1, "cwd": str(ROOT), "started": _now(), "params": params, "git": g,
         "env": environment(d, _tokens(cmd), dict(os.environ)), "inputs": [file_info(p) for p in data_in],
         "attempts": []}
    return d, m


def _resume(d: Path, g: dict) -> dict:
    m = json.loads((d / "manifest.json").read_text())
    last = m["attempts"][-1] if m.get("attempts") else None
    if last and last["status"] == "running":
        last["status"] = "lost"  # killed without a signal (preemption, node failure)
    if g["commit"] != m["git"]["commit"] or g["dirty"] != m["git"]["dirty"]:
        m["git_changed_between_attempts"] = True
        print(f"[xp] WARNING: code changed since attempt 1 ({m['git']['commit'][:10]} -> {g['commit'][:10]})",
              file=sys.stderr)
    return m


def _finalize(m: dict, d: Path, outputs: list[str], artifacts: list[str]) -> None:
    if (d / "inputs.jsonl").exists():  # declared by the script via provenance.input()
        by_path = {i["path"]: i for i in m["inputs"]}
        for line in open(d / "inputs.jsonl"):
            i = json.loads(line)
            by_path.setdefault(i["path"], i)
        m["inputs"] = list(by_path.values())
    if (d / "config.yaml").exists():  # resolved config written by the config module
        import yaml
        m["params"] = {**(m.get("params") or {}), **(yaml.safe_load((d / "config.yaml").read_text()) or {})}
        m["params_source"] = "config"
    elif (d / "args.jsonl").exists():  # no config: the argparse result the sitecustomize hook recorded
        caps = [json.loads(l) for l in open(d / "args.jsonl") if l.strip()]
        if caps:  # the main parse: the first process's fullest record (subparsers record a partial one first)
            first = [c for c in caps if c["pid"] == caps[0]["pid"]]
            best = max(first, key=lambda c: len(c["args"]))
            m["params"] = {**(m.get("params") or {}), **best["args"]}
            m["params_source"] = "argparse"
            m["argparse_prog"] = best["prog"]
    extra = d / "extra"
    if extra.exists():
        m["extra"] = {f.stem: json.loads(f.read_text()) for f in sorted(extra.glob("*.json"))}
    m["outputs"] = [{**file_info(f, OUTPUT_HASH_LIMIT), "path": str(f.relative_to(d))} for f in sorted(d.rglob("*"))
                    if f.is_file() and f.name not in BOOKKEEPING
                    and f.relative_to(d).parts[0] not in ("extra", "untracked", "code")]
    m["outputs"] += [{**file_info(Path(x)), "external": True} for x in outputs]  # written outside the run dir
    # Artifacts: large outputs kept outside the run dir (checkpoints), from --artifact or provenance.artifact().
    declared = [json.loads(l)["path"] for l in open(d / "artifacts.jsonl")] if (d / "artifacts.jsonl").exists() else []
    m["artifacts"] = [artifact_info(ROOT / a) for a in dict.fromkeys(artifacts + declared)]
    write(m, d)


def resolve_meta(cmd: list[str], name: str | None, purpose: str | None, group: str | None) -> tuple:
    """name, purpose, group, tags: command-line flags win over the command's config `run:` section; the group falls
    back to $<PREFIX>_RUN_GROUP, then to the adapter's suggest_group(name, command), then `misc`."""
    meta = hook("run_meta")(cmd)
    name = name or meta.get("name")
    purpose = purpose or meta.get("purpose")
    if not name or not purpose:
        sys.exit("xp run: give --name and --purpose, or put run.name / run.purpose in the command's --config")
    command = cmd[0] if len(cmd) == 1 else shlex.join(cmd)
    group = group or meta.get("group") or os.environ.get(_env("RUN_GROUP")) or hook("suggest_group")(name, command) \
        or None
    return name, purpose, group, list(meta.get("tags") or [])


def run(cmd: list[str], name: str | None, purpose: str | None, inputs: list[str], outputs: list[str],
        artifacts: list[str], params: dict, allow_dirty: bool, wandb_run_id: bool = False,
        group: str | None = None) -> int:
    name, purpose, group, tags = resolve_meta(cmd, name, purpose, group)
    g = git_state()
    if g["dirty"] and not allow_dirty:
        sys.exit("xp run: uncommitted code changes:\n  " + "\n  ".join(g["dirty_files"]) +
                 "\nCommit first (WIP commits are fine), or pass --allow-dirty to save the diff with the run.")
    _warn_if_not_execd()
    suffix = _slurm_suffix()
    existing = sorted(RUNS.glob("[0-9]" * 8 + "-" + "[0-9]" * 6 + f"-{slug(name)}{suffix}")) if suffix else []
    if existing:
        d = existing[-1]
        m = _resume(d, g)
        if m["status"] == "ok":
            print(f"[xp] {d.name} already completed; nothing to do", file=sys.stderr)
            return 0
    else:
        d, m = _new_run(cmd, name, purpose, inputs, params, g, suffix, group, tags)
    run_id = d.name
    attempt = {"n": len(m["attempts"]) + 1, "started": _now(), "status": "running", "host": socket.gethostname(),
               "commit": g["commit"], "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
               "slurm_restart_count": int(os.environ.get("SLURM_RESTART_COUNT", 0))}
    m["attempts"].append(attempt)
    m["status"] = "running"
    write(m, d)
    print(f"[xp] run {run_id} (attempt {attempt['n']})  ->  {rel(d)}", file=sys.stderr, flush=True)

    env = {**os.environ, _env("RUN_DIR"): str(d), _env("RUN_ID"): run_id, _env("RUN_NAME"): m["name"],
           _env("RUN_PURPOSE"): m["purpose"], _env("RUN_ATTEMPT"): str(attempt["n"]),
           _env("RUN_GROUP"): m.get("group") or "", _env("RUN_TAGS"): json.dumps(m.get("tags") or []),
           _env("CAPTURE_ARGS"): "1", "XP_ENV_PREFIX": PREFIX,
           "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), str(SITE), os.environ.get("PYTHONPATH")]))}
    if wandb_run_id:  # one wandb run per xp run; a requeued attempt resumes it
        env.update(WANDB_RUN_ID=re.sub(r"[^\w-]", "-", run_id), WANDB_RESUME="allow")
    shell = m["shell"]
    t0 = time.time()
    for s in SIGNAL_STATUS:  # a backgrounded runner (xp_run.sh) starts with SIGINT ignored; don't pass that on
        if signal.getsignal(s) == signal.SIG_IGN:
            signal.signal(s, signal.SIG_DFL)
    p = subprocess.Popen(m["command"] if shell else shlex.split(m["command"]), shell=shell, cwd=ROOT, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    got = []

    def on_signal(sig, _frame):
        got.append(sig)
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            return

        def kill_later():
            time.sleep(GRACE_S)
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
        threading.Thread(target=kill_later, daemon=True).start()

    for s in SIGNAL_STATUS:
        signal.signal(s, on_signal)
    stop = threading.Event()

    def beat():
        while True:
            (d / "heartbeat").write_text(f"{time.time():.0f}\n")
            if stop.wait(HEARTBEAT_S):
                return
    threading.Thread(target=beat, daemon=True).start()

    with open(d / "stdout.log", "ab") as log:
        if attempt["n"] > 1:
            log.write(f"\n[xp] ===== attempt {attempt['n']} on {attempt['host']} at {attempt['started']} =====\n"
                      .encode())
        for line in p.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.flush()
            log.write(line)
            log.flush()
    rc = p.wait()
    stop.set()
    status = SIGNAL_STATUS[got[0]] if got else ("ok" if rc == 0 else "failed")
    attempt.update(status=status, exit_code=rc, finished=_now(), duration_s=round(time.time() - t0, 1))
    m.update(status=status, exit_code=rc, finished=attempt["finished"],
             duration_s=round(sum(a.get("duration_s", 0) for a in m["attempts"]), 1))
    _finalize(m, d, outputs, artifacts)
    print(f"[xp] {status} (exit {rc}, {attempt['duration_s']}s): {run_id}, {len(m['outputs'])} outputs, "
          f"{len(m['artifacts'])} artifacts", file=sys.stderr)
    return rc
