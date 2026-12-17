---
name: experiment
description: Start, run, update, or close out a tracked experiment in {{project}} (campaign → experiment → runs, with provenance). Use when the user asks for an experiment, test, or analysis whose results should be recorded, when updating takeaways, or when reproducing a past result.
---

# Experiment workflow

Read `experiments/README.md` first (concepts, tiers, CLI). `xp` below means `{{cli}}`, run from the repo root
with the project venv active.

## Decide the tier

- The user wants a quick number for the conversation → answer untracked. Don't cite it in docs.
- The result informs a takeaway, or the user asked for an experiment → tracked (`xp run`).
- Unclear → ask in one line ("Track this as a run in <experiment>, or a quick untracked answer?").

## Start

1. Find the campaign in `experiments/INDEX.md`. If no experiment fits, scaffold one:
   `xp new <campaign>/<slug> --title "..."`.
2. Fill **Context** (question, why, setup) and **Plan** (checklist) before launching anything.
3. `xp log <campaign>/<slug> "started: ..."`.

## Run

1. Put reusable logic in a committed script. Scripts use `provenance.out_path`, `provenance.input`, and
   `provenance.record` (`from {{pkg}} import provenance`). Commit before running.
2. `xp run --name <slug> --purpose "<one line>" -- <cmd>`. Long jobs: `run_in_background`. Cluster jobs: put
   `exec xp run` inside the sbatch script (several runs: `xp_run` from `{{pkg_path}}/xp_run.sh`), pass checkpoints
   with `--artifact`, use `provenance.wandb_init`, and bring results back with `xp pull <cluster> <job id>` (see
   "Cluster runs" in experiments/README.md).
3. Log each run: `xp log ... "[run:<id>] <what/why>; result: ..."`. Log failed runs and dead ends too.
4. Derived numbers (tables, plots) come from a run that reads the earlier run's outputs (lineage is automatic),
   not from ad hoc code. Copy small final tables and plots into `results/` and cite the run next to them.

## Update the docs (whenever results come in)

- **Takeaways** first: short and current. Each top-level bullet cites `[run:<id>]` / `[exp:...]`. Mark
  superseded ones or delete them.
- Tick **Plan** items. Keep **Reproduce** to what manifests can't say (order of runs, manual steps).
- Update the campaign README's takeaways when an experiment changes the big picture.
- `xp index && xp check` must pass. Then commit code + `experiments/` together. Never commit secrets.

## Reproduce a result

`xp show <id>` → re-run in a scratch worktree → `xp compare <old> <new>`.

## Provenance code

`{{pkg_path}}/` is vendored from research-kit. Fix bugs in the kit (`~/research-kit/provenance/xp`), then
`kit-provenance upgrade`; if you must fix it here first, port the change back (`kit-provenance diff` shows it).
