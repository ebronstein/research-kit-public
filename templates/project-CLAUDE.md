## Overview

<One or two lines: the research question and what this repo does.>

Shared, cross-project instructions (clusters, slurm, conventions,
knowledge index) come from `~/research-kit/global/CLAUDE.md`, which is imported
through `~/.claude/CLAUDE.md`. Sessions on a machine without
the kit don't see it, so repeat anything they must know here.

Environment: run `source <path to venv>/bin/activate` before commands that need project dependencies.
Cluster venvs: <cluster: path>. Package manager: uv

## Plan and task docs (multi-session work)

- `plan/PLAN.md`, `plan/STATUS.md`, `plan/DECISIONS.md` are the high-level plan. Only the
  supervisor session (started with `/supervise`) edits them. Every other session is a worker:
  read them, don't edit them.
- A worker with a task folder `plan/tasks/<slug>/` keeps its own `PLAN.md` / `STATUS.md` /
  `DECISIONS.md` up to date on its branch (templates: `~/research-kit/templates/plan/task/`).
- Don't reopen anything in `plan/DECISIONS.md` without new evidence; report the evidence to the
  supervisor instead.
- Workers commit only on their own branch, and never check out `main`, push or merge.

## Scripts

<Main train / eval / analysis entry points.>

## Runs and checkpoints

- Every training/eval launch: `python -m <pkg>.provenance run --name ... --purpose ... -- <cmd>` (`xp run`;
  rules in `experiments/README.md`). Takeaways go in `experiments/<campaign>/<slug>/` and cite run ids;
  `xp check` passes before results are cited. Cluster runs come back with `xp pull <cluster>`.
- Checkpoints: `storage.yaml`; prune only via `kit-storage plan` → `prune` (skill `storage-cleanup`).
- <Required wandb tags, run groups, where run dirs and checkpoints live on each cluster.>

## Project-specific cluster notes

<Data paths, model caches, partitions or accounts this project prefers.>
