"""Run manifests: git state, environment, file hashes."""
import hashlib
import json
import os
import re
import platform
import shutil
import socket
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

from .settings import CLUSTER_ENV, DOC_PREFIXES, EXTERNAL_DIR, PATHS, ROOT, env, hook

# The machine's work root: the main checkout on your dev machine, the cluster work dir on a cluster. Every worktree's data/ is
# a symlink into it.
_DATA = ROOT / PATHS["data"]
WORK = _DATA.resolve().parent if _DATA.exists() else ROOT
# Run dirs live at RUNS_ROOT/<group>/<run_id> (group e.g. <task>/<area>/<name>), gitignored.
RUNS_ROOT = Path(os.environ.get(env("RUNS_ROOT")) or WORK / PATHS["runs_root"])
# Flat index by run id: data/runs/<run_id> is a symlink to the run's dir (older runs are still real dirs here until
# `xp migrate` moves them). Always look runs up through RUNS / run_id.
RUNS = ROOT / PATHS["runs"]
EXPERIMENTS = ROOT / PATHS["experiments"]
MANIFESTS = EXPERIMENTS / "runs"  # committed copy of every manifest
# Groups of runs made before groups existed (manifests are historical and never edited): run_id<TAB>group.
# Where the checkout is read-only, point <PREFIX>_GROUP_MAP at a writable file and `xp migrate` writes there instead.
GROUP_MAP = Path(os.environ.get(env("GROUP_MAP")) or EXPERIMENTS / "run_groups.tsv")
RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[a-z0-9-]+(-j[0-9_]+)?$")
DEFAULT_GROUP = "misc"
# Uncommitted changes under these paths (or to any .md) can't change results, so they don't make a run dirty.
CODE_EXT = {".py", ".sh", ".sbatch", ".js", ".html", ".css", ".toml", ".yaml", ".yml", ".cfg", ".ipynb"}
HASH_LIMIT = 2 * 1024**3  # skip hashing beyond this many bytes per input (record size only)
OUTPUT_HASH_LIMIT = 512 * 1024**2  # per file in the run dir; put checkpoints outside it and pass --artifact
STALE_S = 10 * 60  # a "running" run whose heartbeat is older than this is presumed dead


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def rel(p: Path) -> str:
    """Portable form of a path: relative to the checkout, else to the work root (runs/..., data/...), else absolute."""
    p = Path(hook("perm_path")(str(Path(p).resolve())))  # e.g. a TTL-backed dir is recorded by its permanent name
    for base in (ROOT, WORK):
        if p.is_relative_to(base):
            return str(p.relative_to(base))
    return str(p)


def resolve_rel(path: str) -> Path:
    """Inverse of rel(): a recorded path back to a path on this machine."""
    p = Path(path)
    if p.is_absolute():
        return p
    return ROOT / p if (ROOT / p).exists() or not (WORK / p).exists() else WORK / p


def run_id_of(p: Path) -> str | None:
    """The run that owns a path under the runs tree (or the legacy data/runs), if any."""
    p = Path(p).resolve()
    for base in (RUNS_ROOT.resolve(), RUNS.resolve()):
        if p.is_relative_to(base):
            for part in p.relative_to(base).parts:
                if RUN_ID_RE.match(part):
                    return part
    return None


def check_group(group: str) -> str:
    group = group.strip("/")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*(/[a-z0-9][a-z0-9_.-]*)*", group) or group.startswith("_"):
        raise ValueError(f"bad run group {group!r}: lowercase path like <task>/<area>/<name>")
    return group


def group_slug(s: str) -> str:
    """A model or dataset name as a group path component."""
    return re.sub(r"[^a-z0-9_.-]+", "-", str(s).lower()).strip("-.") or "unknown"


def place(run_id: str, group: str | None) -> Path:
    """Create RUNS_ROOT/<group>/<run_id> and its index symlink RUNS/<run_id>. Returns the index path."""
    d = RUNS_ROOT / check_group(group or DEFAULT_GROUP) / run_id
    d.mkdir(parents=True)
    link(run_id, d)
    return RUNS / run_id


def link(run_id: str, target: Path) -> None:
    """Point the index entry RUNS/<run_id> at target (absolute, so it survives the index dir being moved)."""
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = RUNS / f".{run_id}.tmp"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(Path(target).resolve())
    os.replace(tmp, RUNS / run_id)  # atomic swap of the symlink


def group_of(run_id: str) -> str | None:
    """The group a run's dir sits in on this machine (None if absent or not migrated yet)."""
    d = (RUNS / run_id)
    if not d.is_symlink():
        return None
    p = d.resolve()
    return str(p.parent.relative_to(RUNS_ROOT.resolve())) if p.is_relative_to(RUNS_ROOT.resolve()) else None


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_info(p: Path, limit: int = HASH_LIMIT) -> dict:
    """Path, size and content hash of a file or directory; notes the producing run for paths under data/runs."""
    p = Path(p).resolve()
    info = {"path": rel(p)}
    rid = run_id_of(p)
    if rid:
        info["from_run"] = rid
    if not p.exists():
        return {**info, "missing": True}
    files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file())
    size = sum(f.stat().st_size for f in files)
    info["bytes"] = size
    if p.is_dir():
        info["n_files"] = len(files)
    if size > limit:
        return {**info, "sha256": None, **({"fingerprint": fingerprint(p, files)} if p.is_dir() else {})}
    if p.is_file():
        info["sha256"] = sha256(p)
    else:
        h = hashlib.sha256()
        for f in files:
            h.update(f"{f.relative_to(p)}\0{sha256(f)}\n".encode())
        info["sha256"] = h.hexdigest()
    return info


SMALL = 1024**2


def fingerprint(p: Path, files: list[Path] | None = None) -> str:
    """Cheap identity of a big directory (model, checkpoint, Arrow dataset): every file's relative path and size, plus
    the content of files under 1 MB (configs, tokenizer files, safetensors index)."""
    files = files if files is not None else sorted(f for f in p.rglob("*") if f.is_file())
    h = hashlib.sha256()
    for f in files:
        st = f.stat().st_size
        h.update(f"{f.relative_to(p)}\0{st}\0{sha256(f) if st < SMALL else ''}\n".encode())
    return h.hexdigest()


def is_model_dir(p: Path) -> bool:
    """A directory worth recording as an input when named in a command: model/checkpoint/adapter/HF dataset."""
    return p.is_dir() and any((p / f).exists() for f in ("config.json", "adapter_config.json", "dataset_info.json",
                                                       "state.json", "model.safetensors.index.json"))


def artifact_info(p: Path) -> dict:
    """Path, size and mtime of a large output kept outside the run dir (checkpoints, logs). Not hashed."""
    p = Path(p).resolve()
    if not p.exists():
        return {"path": rel(p), "missing": True}
    files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()]
    return {"path": rel(p), "bytes": sum(f.stat().st_size for f in files), "n_files": len(files),
            "mtime": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(max(f.stat().st_mtime for f in files)))
            if files else None}


def group_map() -> dict[str, str]:
    if not GROUP_MAP.exists():
        return {}
    return dict(line.split("\t")[:2] for line in GROUP_MAP.read_text().splitlines() if line and not line.startswith("#"))


def run_group(m: dict) -> str | None:
    """A run's group: from its manifest (runs since groups exist), else experiments/run_groups.tsv."""
    return m.get("group") or group_map().get(m["run_id"])


GROUP_MAP_HEADER = "# run_id<TAB>group for runs recorded before manifests had a group (see the provenance adapter)\n"


def record_group(run_id: str, group: str) -> None:
    """Add or update a legacy run's group in experiments/run_groups.tsv (sorted, one line per run)."""
    groups = group_map()
    groups[run_id] = group
    GROUP_MAP.parent.mkdir(parents=True, exist_ok=True)
    GROUP_MAP.write_text(GROUP_MAP_HEADER
                         + "".join(f"{r}\t{g}\n" for r, g in sorted(groups.items())))


def heartbeat_age(run_id: str) -> float | None:
    """Seconds since the run last wrote its heartbeat, if its run dir is present locally."""
    hb = RUNS / run_id / "heartbeat"
    return time.time() - float(hb.read_text()) if hb.exists() else None


def status(m: dict) -> str:
    """The manifest status; for a "running" run killed without finalizing: "dead" if `xp pull` found its slurm job
    gone, "stale" if its heartbeat stopped."""
    if m["status"] != "running":
        return m["status"]
    pulled = RUNS / m["run_id"] / ".pulled.json"
    if pulled.exists() and json.loads(pulled.read_text()).get("slurm_job_gone"):
        return "dead"
    age = heartbeat_age(m["run_id"])
    return "stale" if age is not None and age > STALE_S else "running"


def git_state() -> dict:
    changed = []
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT,
                            capture_output=True, text=True).stdout  # not git(): strip() eats the first status column
    for line in status.splitlines():
        path = line[3:].split(" -> ")[-1].strip('"')
        changed.append((line[:2], path))
    code = [(s, p) for s, p in changed if not p.startswith(DOC_PREFIXES) and not p.endswith(".md")]
    return {"commit": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(code), "dirty_files": [p for _, p in code],
            "untracked": [p for s, p in code if s == "??"]}


def save_dirty_state(g: dict, d: Path) -> None:
    """Save everything needed to rebuild a dirty tree: the tracked diff plus copies of untracked code files."""
    tracked = [p for p in g["dirty_files"] if p not in g["untracked"]]
    if tracked:
        diff = subprocess.run(["git", "diff", "--binary", "HEAD", "--", *tracked], cwd=ROOT,
                              capture_output=True).stdout
        (d / "git.diff").write_bytes(diff)
        g["diff_sha256"] = hashlib.sha256(diff).hexdigest()
    for p in g["untracked"]:
        src = ROOT / p
        if src.is_file() and src.stat().st_size < 5 * 1024**2:
            dst = d / "untracked" / p
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


_PKGS = ("import importlib.metadata as m, sys, platform; "
         "print(platform.python_version()); "
         "print('\\n'.join(sorted(f\"{d.metadata['Name']}=={d.version}\" for d in m.distributions())))")


def _venv_name(executable: str) -> str | None:
    """The venv dir name of an interpreter, e.g. `my-project` (None if not a venv)."""
    p = Path(executable)
    return p.parent.parent.name if p.parent.name == "bin" and (p.parent.parent / "pyvenv.cfg").exists() else None


def interpreter_info(executable: str, d: Path, fname: str) -> dict:
    """Python version, venv, and installed packages (saved to d/fname) of an interpreter."""
    try:
        out = subprocess.run([executable, "-I", "-c", _PKGS], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"executable": executable, "error": str(e)}
    version, _, pkgs = out.partition("\n")
    (d / fname).write_text(pkgs)
    return {"executable": executable, "venv": _venv_name(executable), "python": version,
            "packages_file": fname, "packages_sha256": hashlib.sha256(pkgs.strip().encode()).hexdigest()}


def _env_name(name: str) -> str:
    return env(name)


def command_python(tokens: list[str], env: dict) -> str | None:
    """The interpreter a command runs in: its first word if it is a python (after VAR=x / env), else $<PREFIX>_CMD_PYTHON
    (set it in sbatch scripts that run a different venv's python inside a shell command)."""
    toks = [t for t in tokens]
    while toks and (toks[0] == "env" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0])):
        toks.pop(0)
    if toks and Path(toks[0]).name.startswith("python"):
        found = shutil.which(toks[0], path=env.get("PATH"))
        if found:
            return found
    return env.get(_env_name("CMD_PYTHON"))


def external_repos() -> dict:
    """Commit (and dirtiness) of each git checkout under provenance.yaml's external_dir (off unless configured)."""
    out = {}
    if not EXTERNAL_DIR:
        return out
    ext = ROOT / EXTERNAL_DIR
    for d in sorted(ext.iterdir()) if ext.is_dir() else []:
        if (d / ".git").exists():
            g = lambda *a: subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True).stdout.strip()
            out[d.name] = {"commit": g("rev-parse", "HEAD"), "dirty": bool(g("status", "--porcelain"))}
    return out


def _same_interpreter(a: str, b: str) -> bool:
    """Same environment: compare the bin dirs, not the executables. A venv's bin/python is a symlink to its base
    python, so resolving the executable maps every venv built on one base to the same file."""
    return Path(a).absolute().parent.resolve() == Path(b).absolute().parent.resolve()


def environment(d: Path, cmd_tokens: list[str] | None = None, run_env: dict | None = None) -> dict:
    pkgs = sorted(f"{x.metadata['Name']}=={x.version}" for x in metadata.distributions())
    (d / "packages.txt").write_text("\n".join(pkgs) + "\n")
    env = {"python": platform.python_version(), "executable": sys.executable, "venv": _venv_name(sys.executable),
           "packages_sha256": hashlib.sha256("\n".join(pkgs).encode()).hexdigest(),
           "host": socket.gethostname(), "cluster": next((os.environ[k] for k in CLUSTER_ENV if os.environ.get(k)), None)}
    for k in ("SLURM_JOB_ID", "SLURM_ARRAY_TASK_ID", "CUDA_VISIBLE_DEVICES"):
        if k in os.environ:
            env[k.lower()] = os.environ[k]
    py = command_python(cmd_tokens or [], run_env or dict(os.environ))
    if py and not _same_interpreter(py, sys.executable):
        env["command_python"] = interpreter_info(py, d, "packages_command.txt")
    ext = external_repos()
    if ext:
        env["external"] = ext
    return env


def write(m: dict, d: Path) -> None:
    text = json.dumps(m, indent=1, default=str) + "\n"
    (d / "manifest.json").write_text(text)
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    (MANIFESTS / f"{m['run_id']}.json").write_text(text)


def load(run_id: str) -> dict | None:
    for p in (MANIFESTS / f"{run_id}.json", RUNS / run_id / "manifest.json"):
        if p.exists():
            return json.loads(p.read_text())
    return None
