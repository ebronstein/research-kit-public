"""xp: experiment provenance CLI. `python -m <pkg>.provenance <command> -h` for each command.

  run      execute a command as a tracked run:  run --name N --purpose P [--in F] [--artifact D] -- <cmd...>
  new      scaffold an experiment (and its campaign if new):  new <campaign>/<slug> --title T
  log      append a dated entry to an experiment's log.md
  index    regenerate experiments/INDEX.md
  check    lint experiment docs and the runs they cite
  ls       list runs
  show     one run's provenance, lineage, and how to reproduce it
  compare  compare two runs' outputs by hash (e.g. a reproduction against the original)
  pull     copy cluster runs here and register them:  pull <cluster> <run id...> | --since DAYS | --missing
  mv       move a run to another group:  mv <run id> <group>
  migrate  move legacy data/runs/<id> dirs into runs/<group>/ (dry run unless --apply)
  release  publish a run's files as a named dataset:  release <run id> <task>/<name> --note "..."
  import   register an external file (download) as a run:  import <path> --name N --source URL
"""
import argparse
import json
import shlex
import sys

from . import docs
from .manifest import MANIFESTS, RUNS, heartbeat_age, load, rel, run_group, status
from .settings import CLI, CLUSTERS, env, task_example


def _ls(a):
    ms = [json.loads(p.read_text()) for p in sorted(MANIFESTS.glob("*.json"))]
    ms = [m for m in ms if not a.grep or a.grep in m["run_id"] + m["name"] + m["purpose"]]
    if a.group:
        ms = [m for m in ms if (run_group(m) or "").startswith(a.group)]
    ms = ms[-a.n:]
    for m in ms:
        flag = "*" if m["git"]["dirty"] else " "
        n = len(m.get("attempts", []))
        st = status(m) + (f" x{n}" if n > 1 else "")
        print(f"{m['run_id']:52} {st:13} {m['git']['commit'][:8]}{flag} {m['purpose'][:60]}")


def _show(a):
    m = load(a.run_id)
    if m is None:
        sys.exit(f"no manifest for {a.run_id}")
    g = m["git"]
    print(f"{m['run_id']}  [{status(m)}, exit {m.get('exit_code')}, {m.get('duration_s')}s]")
    print(f"purpose: {m['purpose']}")
    print(f"group:   {run_group(m) or '(ungrouped)'}  dir: {rel(RUNS / m['run_id'])}")
    print(f"commit:  {g['commit']} ({g['branch']})" + ("  DIRTY: " + ", ".join(g["dirty_files"]) if g["dirty"] else ""))
    print(f"host:    {m['env']['host']}" + (f"  slurm {m['env']['slurm_job_id']}" if "slurm_job_id" in m["env"] else ""))
    print(f"command: {m['command']}")
    if len(m.get("attempts", [])) > 1 or status(m) != m["status"]:
        for t in m["attempts"]:
            print(f"  attempt {t['n']}: {t['status']} on {t['host']} {t['started']} -> {t.get('finished', '?')}"
                  f"  (slurm restart {t.get('slurm_restart_count', 0)}, commit {t['commit'][:8]})")
        if m.get("git_changed_between_attempts"):
            print("  WARNING: code changed between attempts")
    age = heartbeat_age(m["run_id"])
    if m["status"] == "running" and age is not None:
        print(f"heartbeat: {age / 60:.1f} min ago")
    if m.get("params"):
        print(f"params ({m.get('params_source', 'cli')}):  {json.dumps(m['params'], default=str)[:2000]}")
    for k, v in m.get("extra", {}).items():
        print(f"extra.{k}: {json.dumps(v)}")
    print("inputs:")
    for i in m["inputs"]:
        src = f"  <- run {i['from_run']}" if "from_run" in i else ""
        print(f"  {i['path']}  {(i.get('sha256') or 'unhashed')[:12]}{src}")
    print("outputs:")
    for o in m.get("outputs", []):
        print(f"  {o['path']}  {(o.get('sha256') or 'unhashed')[:12]}  {o.get('bytes', 0):,} B")
    if m.get("artifacts"):
        print("artifacts (not hashed; on the host that ran it):")
        for x in m["artifacts"]:
            print(f"  {x['path']}  {x.get('bytes', 0):,} B, {x.get('n_files', 0)} files" + ("  MISSING" if x.get("missing") else ""))
    pulled = RUNS / m["run_id"] / ".pulled.json"
    if pulled.exists():
        pj = json.loads(pulled.read_text())
        print(f"pulled from {pj['from']} at {pj['at']}" + (f"; left there: {', '.join(pj['skipped'])}" if pj["skipped"] else ""))
    parents = sorted({i["from_run"] for i in m["inputs"] if "from_run" in i})
    print("\nreproduce (in a scratch worktree):")
    print(f"  git worktree add ../repro-{m['run_id'][:15]} {g['commit'][:12]} && cd ../repro-{m['run_id'][:15]}")
    if g["dirty"]:
        print(f"  git apply {RUNS / m['run_id'] / 'git.diff'}   # plus files in {rel(RUNS / m['run_id'])}/untracked/")
    if parents:
        print(f"  # inputs come from runs {', '.join(parents)}: reproduce those first, or reuse their outputs")
    print(f"  {CLI} run --name {shlex.quote(m['name'])} --purpose {shlex.quote('repro of ' + m['run_id'])} "
          f"-- {shlex.quote(m['command']) if m.get('shell') else m['command']}")
    if m.get("params_source") == "config":
        print(f"  # or with the saved resolved config: <script> --config {rel(RUNS / m['run_id'])}/config.yaml")
    cp = m.get("env", {}).get("command_python")
    if cp:
        print(f"  # the command ran in venv {cp.get('venv')} ({cp.get('executable')}); packages: packages_command.txt")
    print(f"  {CLI} compare {m['run_id']} <new_run_id>")


def _compare(a):
    ms = [load(r) for r in (a.a, a.b)]
    if None in ms:
        sys.exit("missing manifest")
    outs = [{o["path"]: o.get("sha256") for o in m.get("outputs", [])} for m in ms]
    same = True
    for p in sorted(set(outs[0]) | set(outs[1])):
        s = "same" if outs[0].get(p) == outs[1].get(p) and outs[0].get(p) else "DIFFERENT"
        same &= s == "same" or p == "stdout.log"
        print(f"  {s:9} {p}")
    print("outputs identical (ignoring stdout.log)" if same else "outputs differ")


def main():
    ap = argparse.ArgumentParser(prog="xp", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="execute a command as a tracked run")
    r.add_argument("--name", help="short slug, e.g. gsm8k-eval-base (default: the config's run.name)")
    r.add_argument("--purpose", help="one line: why this run exists (default: the config's run.purpose)")
    r.add_argument("--group", help=f"run dir group, e.g. {task_example('<area>/<name>')} (default: config run.group, "
                                   f"${env('RUN_GROUP')}, else the adapter's suggest_group)")
    r.add_argument("--in", dest="inputs", action="append", default=[], help="data file/dir read (repeatable)")
    r.add_argument("--out", dest="outputs", action="append", default=[], help="output written outside the run dir")
    r.add_argument("--artifact", dest="artifacts", action="append", default=[],
                   help="large output kept outside the run dir, e.g. a checkpoint dir (recorded, not hashed)")
    r.add_argument("--wandb-run-id", action="store_true",
                   help="set WANDB_RUN_ID from the run id (+WANDB_RESUME=allow): requeued attempts resume one wandb run")
    r.add_argument("--param", action="append", default=[], help="k=v recorded in the manifest (repeatable)")
    r.add_argument("--allow-dirty", action="store_true", help="run with uncommitted code; the diff is saved")
    r.add_argument("command", nargs=argparse.REMAINDER, help="-- <cmd...> (one quoted string runs in a shell)")
    n = sub.add_parser("new", help="scaffold <campaign>/<slug> (or just <campaign>)")
    n.add_argument("path")
    n.add_argument("--title", required=True)
    n.add_argument("--campaign-title")
    lg = sub.add_parser("log", help="append to <campaign>/<slug>/log.md")
    lg.add_argument("path")
    lg.add_argument("text")
    sub.add_parser("index", help="regenerate experiments/INDEX.md")
    c = sub.add_parser("check", help="lint docs and cited runs")
    c.add_argument("paths", nargs="*", help="limit to these experiment/campaign dirs")
    c.add_argument("--no-verify-outputs", action="store_true", help="skip re-hashing local run outputs")
    ls = sub.add_parser("ls", help="list runs")
    ls.add_argument("grep", nargs="?")
    ls.add_argument("-n", type=int, default=50)
    ls.add_argument("--group", help=f"only runs in this group (prefix), e.g. {task_example('<area>')}")
    s = sub.add_parser("show", help="provenance and repro recipe for a run")
    s.add_argument("run_id")
    cp = sub.add_parser("compare", help="compare two runs' output hashes")
    cp.add_argument("a")
    cp.add_argument("b")
    pl = sub.add_parser("pull", help="copy cluster run dirs here and register their manifests")
    pl.add_argument("cluster", choices=sorted(CLUSTERS), help="a cluster from provenance.yaml")
    pl.add_argument("ids", nargs="*", help="run ids or substrings (e.g. a slurm job id)")
    pl.add_argument("--since", type=float, help="all runs started in the last DAYS days")
    pl.add_argument("--max-size", default="100M", help="leave larger files on the cluster (rsync --max-size)")
    pl.add_argument("--runs-glob", action="append", help="override the cluster's <checkout>/data/runs glob(s)")
    pl.add_argument("--missing", action="store_true", help="every cluster run with no manifest here")
    pl.add_argument("--dry-run", action="store_true")
    mv = sub.add_parser("mv", help="move a run to another group")
    mv.add_argument("run_id")
    mv.add_argument("group")
    mg = sub.add_parser("migrate", help="move legacy data/runs/<id> dirs into runs/<group>/<id> (symlink left behind)")
    mg.add_argument("--map", help="TSV of run_id<TAB>group overriding the rules")
    mg.add_argument("--exclude", action="append", default=[], help="skip run ids containing this (repeatable)")
    mg.add_argument("--plan-out", help="write the plan (run_id, group, note) as TSV")
    mg.add_argument("--apply", action="store_true", help="actually move (default: dry run)")
    mg.add_argument("--swap-index", action="store_true",
                    help="after migrating: make data/runs a symlink to runs/_by_id (one-time)")
    mg.add_argument("--force", action="store_true", help="--swap-index even with real dirs left (runs in flight)")
    rl = sub.add_parser("release", help="publish a run's files as data/<task>/<name>/ (immutable, committed card)")
    rl.add_argument("run_id", nargs="?")
    rl.add_argument("name", nargs="?", help=f"<task>/<name>, e.g. {task_example('dataset-v1')}")
    rl.add_argument("--materialize", action="store_true",
                    help="(re)create data/<task>/<name>/ links on this machine from every committed card")
    rl.add_argument("--file", dest="files", action="append", default=[], help="file of the run (default: all outputs)")
    rl.add_argument("--link", dest="links", action="append", default=[],
                    help="NAME=PATH: also link a large artifact kept outside the run (e.g. an Arrow dataset)")
    rl.add_argument("--note", help="one line: what this dataset is")
    im = sub.add_parser("import", help="register external files (downloads) as a run that hashes them")
    im.add_argument("paths", nargs="+")
    im.add_argument("--name", required=True)
    im.add_argument("--source", required=True, help="where it came from (URL, how it was cut)")
    im.add_argument("--group", default=task_example("imports"))
    im.add_argument("--allow-dirty", action="store_true")
    a = ap.parse_args()

    if a.cmd == "run":
        from .runner import run
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not cmd:
            ap.error("run: missing command after --")
        params = dict(p.split("=", 1) for p in a.param)
        sys.exit(run(cmd, a.name, a.purpose, a.inputs, a.outputs, a.artifacts, params, a.allow_dirty,
                     a.wandb_run_id, a.group))
    if a.cmd == "import":
        from .runner import run
        sys.exit(run(["true"], a.name, f"import: {a.source}", [], a.paths, [], {"source": a.source}, a.allow_dirty,
                     group=a.group))
    if a.cmd == "new":
        docs.new(a.path, a.title, a.campaign_title)
    elif a.cmd == "log":
        docs.log(a.path, a.text)
    elif a.cmd == "index":
        docs.index()
    elif a.cmd == "check":
        sys.exit(docs.check(a.paths, not a.no_verify_outputs))
    elif a.cmd == "ls":
        _ls(a)
    elif a.cmd == "show":
        _show(a)
    elif a.cmd == "compare":
        _compare(a)
    elif a.cmd == "pull":
        from .pull import pull
        pull(a.cluster, a.ids, a.since, a.max_size, a.dry_run, a.runs_glob, a.missing)
    elif a.cmd == "mv":
        from .layout import move
        print(move(a.run_id, a.group))
    elif a.cmd == "migrate":
        from . import layout
        if a.swap_index:
            layout.swap_index(a.force)
        else:
            layout.migrate(a.map, a.exclude, a.apply, a.plan_out)
    elif a.cmd == "release":
        from .layout import materialize, release
        if a.materialize:
            print(f"materialized releases up to {materialize()}")
        else:
            release(a.run_id, a.name, a.files, a.links, a.note)


if __name__ == "__main__":
    main()
