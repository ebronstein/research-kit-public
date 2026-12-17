# Experiments: how results are tracked

Every result that informs a conclusion must be traceable: takeaway → run → (commit, command, inputs, outputs).
Code: `{{pkg_path}}/` (vendored from research-kit by `kit-provenance`; settings in `provenance.yaml`).
CLI: `{{cli}} <cmd>`, run from the repo root with the venv active. Below it's abbreviated `xp`; there is
no `xp` binary, so type the full form. [INDEX](INDEX.md) lists everything.

## Concepts

- **Campaign**: a research question (`experiments/<campaign>/README.md`). Its takeaways cite experiments.
- **Experiment**: one question within a campaign (`experiments/<campaign>/<slug>/`): `README.md` (context,
  takeaways, results, plan, reproduce), `log.md` (append-only), `results/` (small committed outputs:
  write-ups, plots, tables).
- **Run**: one executed command, recorded by `xp run`. Runs are global; any experiment may cite any run, and one
  run can serve several experiments. Raw outputs live in `runs/<group>/<run_id>/` (gitignored), reachable by id
  as `data/runs/<run_id>` (a symlink). The manifest is copied to `experiments/runs/<run_id>.json` (committed).
- **Dataset**: a run's files published under a stable name, `data/<task>/<name>/`, with a committed card
  `experiments/datasets/<task>/<name>.yaml`. Configs point at datasets, not at run ids.

## Three tiers of work

| Tier | When | What to do |
|---|---|---|
| **Quick** | A one-off number for the conversation | Inline python or a scratch script. Nothing is recorded, so it **can't be cited** in a takeaway, except as `[untracked]`, which `xp check` flags |
| **Tracked quick** | The number goes into a doc but needs no reusable script | `xp run --name ... --purpose ... -- "python -c '...'"`. The inline code is in the manifest; a scratch script named in the command is copied into the run dir |
| **Run** | Anything that generates data or a reported table/plot | A committed script, run through `xp run` |

If it's unclear whether the user wants a number tracked, ask. A question the user asked inline gets a quick answer
unless they asked for tracking. Promote a quick result to a run as soon as it goes into a takeaway.

## Configs (every reusable script has one)

If the project vendored the config module (`{{pkg}}/config.py`, `kit-provenance vendor --with-config`), a
reusable script (data generation, training, eval, a report whose numbers go into docs) takes YAML configs:
`--config a.yaml [--config b.yaml] [--set key=value]`. Configs live in `configs/`. A script with only argparse
flags is a one-off: its outputs are never cited.

- argparse scripts call `config.parse(ap)` instead of `ap.parse_args()`. Config keys are the option names
  (`max_len` or `max-len`); precedence: script defaults < config files < `--set` < explicit flags. Unknown keys fail.
- `include: [base.yaml]` merges shared pieces (a model, a dataset); `${a.b}` references another key.
- The `run:` section is for xp, not the script: `name`, `purpose`, `group`, `tags`. With it,
  `xp run -- python <script> --config <cfg>` needs no `--name/--purpose/--group`.
- Under `xp run` the resolved config is saved as `<run dir>/config.yaml` and in the manifest's `params`
  (`params_source: config`). `python <script> --config <run dir>/config.yaml` re-runs with the same settings.
- Safety net: every Python process `xp run` starts records what argparse parsed (`args.jsonl`, `params_source:
  argparse`). Frameworks configured another way (Hydra overrides, for example) are recorded only through the
  command line, so keep their configs committed and name them in the command.

## Run dirs, groups and datasets

- Each run dir is `runs/<group>/<run_id>/` under the machine's work root (the main checkout on your dev machine, or the cluster
  work dir that `data/` points into). The group comes from `xp run --group`, the config's `run.group`,
  `${{prefix}}_RUN_GROUP`, or the adapter's `suggest_group` (else `misc`). `xp ls --group <prefix>` lists a group.
- Always address a run by id: `data/runs/<run_id>` is a symlink to its dir, so paths never depend on the group.
  `xp mv <run_id> <group>` regroups.
- `xp release <run_id> <task>/<name> --note "..."` publishes a run's files as `data/<task>/<name>/` (symlinks) and
  writes the card `experiments/datasets/<task>/<name>.yaml` (source run, hashes). Releases are immutable; a new
  build is a new name. `xp release --materialize` recreates the links on another machine from the cards.
- External downloads are registered with `xp import <file> --name N --source URL` (a run that hashes them).
- Each manifest records the runner's venv and, when the command runs another venv's python, that one too
  (`env.command_python`; sbatch scripts that run it inside a shell command set `{{prefix}}_CMD_PYTHON`). It also
  fingerprints model/checkpoint dirs named in the command.

## Running

```bash
xp run --name gsm8k-eval-base --purpose "baseline GSM8K accuracy of the base model" -- python scripts/eval.py --config configs/eval/base.yaml
xp run --name len-stats --purpose "mean response length" --in data/runs/<id>/samples.jsonl -- "python -c '...'"
```

- The tree must be clean (code only; docs and `*.md` don't count). Commit first, WIP commits are fine.
  `--allow-dirty` saves `git diff` plus untracked code into the run dir; use it only for throwaway runs.
- The runner sets `{{prefix}}_RUN_DIR`. Scripts write outputs with `provenance.out_path(name, default)`, declare
  data they read with `open(provenance.input(path))`, and attach extra info with `provenance.record(key, value)`
  (`from {{pkg}} import provenance`). Data files named in the command are recorded automatically; add others with
  `--in`.
- Inputs under `data/runs/<id>/` record `from_run`, so lineage chains across runs (eval run → report run).
- Never edit a run's outputs. To re-process, make a new run that reads the old one (`xp check` re-hashes
  outputs and flags any modified ones).

## Cluster runs (GPU training / eval)

Run `xp run` **inside** the sbatch script, in a cluster checkout of a pushed commit:

```bash
#SBATCH --requeue --open-mode=append          # if the partition is preemptible
cd <checkout>
exec {{cli}} run --name <name> --purpose "<why>" --artifact <ckpt dir> -- <cmd>
```

`exec` is required. Without it, slurm kills the job as soon as the batch shell dies on SIGTERM, before the runner
can finalize the manifest. The runner warns if it wasn't exec'd. Run ids use UTC timestamps on every host.

A script can exec only one command. For several tracked runs in sequence, source the wrapper and call each run
through `xp_run`, which takes the same arguments:

```bash
set -eo pipefail
source {{pkg_path}}/xp_run.sh
xp_run --name <name-a> --purpose "<why>" -- <cmd a>
xp_run --name <name-b> --purpose "<why>" -- <cmd b>
```

`xp_run` keeps the batch shell alive and forwards SIGTERM/SIGINT/SIGHUP to the runner. It waits for the runner to
finalize, then exits the script with 128+signal, so later runs don't start. After a requeue, runs that already
finished print "already completed" and are skipped.

- **Run identity.** Under slurm the run id ends in `-j<SLURM_JOB_ID>` (array jobs: `-j<array id>_<task>`).
- **Requeue / preemption.** A requeued job continues the **same run** as attempt 2, 3, and so on. The command
  sees `{{prefix}}_RUN_ATTEMPT` (`provenance.attempt()`) and must resume from its own latest checkpoint. The
  manifest lists every attempt: host, commit, slurm restart count, and status. An attempt killed without a signal
  is marked `lost`. If the checkout changed between attempts, `xp check` warns.
- **Time limit / scancel.** On SIGTERM, SIGINT or SIGHUP the runner forwards the signal to the command, waits
  up to 20 s, and finalizes the manifest (`terminated` / `interrupted`).
- **Liveness.** A `heartbeat` file is updated every 60 s. If a run still says `running` but its heartbeat is
  over 10 min old, `xp ls` / `xp show` report it as `stale`.
- **Checkpoints are artifacts.** Keep them outside the run dir. Pass `--artifact DIR`, or call
  `provenance.artifact(path)` from the script. Artifacts are recorded by path, size and mtime, never hashed or
  copied. Files inside the run dir over 512 MB are recorded but not hashed.
- **wandb.** Training, eval and generation jobs log to the wandb project in `provenance.yaml`. Call
  `provenance.wandb_init(**kwargs)` instead of `wandb.init`. It adds the run id, group and config `run.tags` to the
  wandb tags, the resolved config and run id to the wandb config, uses the purpose as the wandb notes, records the
  wandb id and url in `extra.wandb`, and on a requeued attempt resumes the same wandb run. For frameworks that call
  `wandb.init` themselves, pass `--wandb-run-id` instead: it sets `WANDB_RUN_ID` from the run id, plus
  `WANDB_RESUME=allow`.
- **Bringing runs back.** On your dev machine, `xp pull <cluster> <run id | job id ...>` or `xp pull <cluster> --since 2`.
  It rsyncs each run dir (files over `--max-size`, default 100M, stay on the cluster and are listed in
  `.pulled.json`) and registers the manifest in `experiments/runs/`. Re-pull to refresh a running job. Commit
  the manifests as usual. Cluster hosts and checkout locations are in `provenance.yaml` (`clusters:`).

## Docs

```bash
xp new <campaign>/<slug> --title "..."   # scaffolds README/log/results, creates the campaign if new
xp log <campaign>/<slug> "launched [run:<id>]; ..."
xp index                                  # regenerate INDEX.md
xp check                                  # lint; run before committing doc changes
```

- **Takeaways**: every top-level bullet cites evidence: `[run:<run_id>]`, `[exp:<campaign>/<slug>]`, or
  `[untracked]` (warned). Keep them current; delete stale ones or mark them *(superseded)*.
- `xp check` is a programmatic linter, not an LLM. It verifies:
  - front matter and required sections;
  - every takeaway bullet cites evidence;
  - every cited run has a manifest, status `ok`, and a commit that exists (warns if the commit isn't pushed);
  - dirty runs have their diff saved;
  - local outputs still match their hashes;
  - `[exp:]` references resolve, and INDEX is current.

  It can't tell whether a number in the prose matches the run. The periodic reproduction audit covers that.
- `xp show <run_id>` prints the reproduction recipe. `xp compare <a> <b>` checks a reproduction's outputs
  against the original's.

## Reproduction audit

Now and then, give a fresh subagent one takeaway and only these docs, and have it reproduce the number
(`xp show`, re-run, `xp compare`). Fix whatever it trips on.

## Project notes

<!-- Project-specific conventions go here: groups in use, cluster checkouts, venvs, caches. -->
