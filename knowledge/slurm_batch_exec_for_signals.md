---
name: slurm_batch_exec_for_signals
description: "the batch shell dies on SIGTERM, then Slurm kills everything; `exec` a wrapper that must clean up"
metadata:
  type: reference
---

On a time limit, `scancel` or requeue, Slurm sends SIGTERM to every process in the job, then SIGKILL after KillWait. But
the non-interactive batch shell dies on SIGTERM at once, and when the batch script's main process exits, Slurm kills
everything left immediately, without waiting for KillWait. So a Python wrapper started as a child of the script never
finishes its SIGTERM cleanup.

**Fix:** make the wrapper the batch process: `exec python wrapper.py ...` as the last line of the script.

**Several wrapped commands in one script** (only one can be exec'd): run each in the background, and have the batch shell
trap the signals, forward them, and wait for the wrapper. Two traps:
- Under `set -e`, the interrupted `wait` returns nonzero and exits the shell. Use `wait $pid || true` inside a
  `while kill -0 $pid` loop.
- A non-interactive shell starts background jobs with SIGINT ignored, and that survives exec. The wrapper should reset it
  to the default before starting children.

The kit's `provenance/xp/xp_run.sh` does this. Sites with `GraceTime=0` preemption send no SIGTERM at all: there only
frequent checkpoints help (`~/docs/preemptible_jobs.md`).
