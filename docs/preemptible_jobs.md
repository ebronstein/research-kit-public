# Preemptible jobs: surviving a Slurm requeue

Some partitions hand out GPUs only as preemptible capacity: `PreemptMode=REQUEUE`, often with `GraceTime=0`. When a
higher-priority job needs the node, yours is killed at once, with no warning signal, and (if submitted with
`--requeue`) restarted from the top of the sbatch script. Slurm keeps the same `SLURM_JOB_ID` and increments
`SLURM_RESTART_COUNT`. Check yours with `scontrol show partition <name>`.

With no grace period there's no "checkpoint on SIGTERM". The only defence is checkpointing often enough that losing the
work since the last checkpoint is acceptable, and making the restarted script find that checkpoint.

## The usual bug is the path, not the checkpoint

Trainers such as SkyRL already save what an exact resume needs (model and optimizer shards, dataloader state, the step)
and write a "latest" pointer last. What breaks is where they look. If checkpoints go into the wandb run directory,

```
.../wandb/run-<timestamp>-<run_id>/files
```

the requeued attempt starts a new wandb run with a new directory, finds nothing to resume, logs something like "No
checkpoint found", and **silently restarts at step 0**. The job looks healthy; only the step counter gives it away.

## What to do

1. **Key the checkpoint directory on something that survives a requeue.** Either pass a fixed `ckpt_path`, or keep a
   small state file keyed on `SLURM_JOB_ID`: attempt 1 records the checkpoint path, attempt 2+ reads it before the
   trainer starts and turns on "resume from latest".
2. **Put that state file on shared storage.** A requeued job can land on another node.
3. **Submit with `--requeue --open-mode=append`.** By default Slurm truncates the log files on restart, which destroys
   the evidence of what happened.
4. **Under `xp run`** the requeued job continues the same run as a new attempt, and the command sees
   `<PREFIX>_RUN_ATTEMPT` (`provenance.attempt()`): above 1 means "resume" (`~/research-kit/provenance/README.md`).
5. **Clean up stale locks.** SIGKILL skips exit traps, so lock files (for example port locks) keyed on the job id
   survive, and the job id still looks alive. Treat a lock from an earlier attempt of the same job as stale.

```bash
#SBATCH --requeue
#SBATCH --open-mode=append
```

## Choosing the checkpoint interval

A preemption costs everything since the last checkpoint. A full checkpoint costs time and space (tens of GB for an 8B
model). Pick an interval where redoing that many steps is cheaper than the extra I/O, and tighten it if preemptions are
frequent. If old checkpoints are pruned to weights only, keep the newest one whole: that's the one a resume needs.

## wandb after a resume

Resuming at step N when the earlier attempt already logged past N makes wandb drop the replayed steps, because steps
must increase. Training is unaffected, but the history has a gap or overlap there. Resuming into the same wandb id has
also lost history after the run finished: see `~/research-kit/knowledge/wandb_resumed_run_history_truncated.md`.

## Check that a resume really happened

Test it once on purpose with `scontrol requeue <jobid>`, and look in the log of attempt 2 for the step it resumed from.
If it started from scratch, check in order: was the job submitted with `--requeue`; does the state file exist; does the
recorded path exist; had the run saved a checkpoint before it was killed.

## Spot VMs

A cloud Spot VM is similar, but nothing restarts the job for you and there's no `SLURM_JOB_ID`. Key the state file on a
name you choose, keep it on a disk that survives the stop, and relaunch the identical command with the same name.
