---
name: wandb_crashed_but_running
description: "after a fatal upload error wandb stops syncing while training continues; check Slurm, then `wandb sync`"
metadata:
  type: reference
---

A run can show as `crashed` while its job trains on. If the server answers an upload with an error that the client treats as
fatal, it stops syncing for good: look for "Fatal error while uploading data" in the job log and `filestream: fatal error` in
the run's `logs/debug-internal.log`.

- Check `squeue` and the job's log before believing the state.
- The data is still written to the local `run-<id>.wandb`.
- After the job has ended, copy the run directory, then upload with `wandb sync --no-skip-online <run dir>`. Without that flag
  it skips runs that were created online. Steps uploaded before the failure may then appear twice: drop duplicates by `_step`.
- Don't use this for a run that was resumed: see [[wandb_resumed_run_history_truncated]].
