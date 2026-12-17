---
name: slurm_accounts_partitions_limits
description: "how to find what you may use, what `QOSMaxGRESPerUser` means, and why short time limits start sooner"
metadata:
  type: reference
---

**Find out what you may use; don't guess.**
- Accounts and QOS: `sacctmgr -nP show assoc user=$USER format=Account,Partition,QOS`.
- Limits per QOS: `sacctmgr -nP show qos format=Name,MaxWall,MaxTRESPerUser,GrpTRES`. They change: read them again before
  acting on an old number.
- Whether a combination is accepted: `sbatch --test-only -A <account> -p <partition> --gres=gpu:1 --time=1:00:00 job.sh`.
  Many sites add submit-time rules that `sacctmgr` doesn't show, so this test is the ground truth. Its start estimate
  ignores per-user GPU caps.
- A denial can mean "you didn't opt in" (a `--comment` or `--constraint` the site requires), not "no access". Read the
  site's docs.

**Reasons a job stays PENDING** (`squeue -u $USER -o '%i %T %l %r'`)
- `QOSMaxGRESPerUser`: you're at your per-user cap, or the scheduler is counting your own higher-priority pending jobs.
  Compare with the QOS's real limit.
- `QOSGrpGRES`: the whole group's pool is full.
- `QOSMaxWallDurationPerJobLimit`: the time limit exceeds the QOS maximum. It will never start: see
  [[slurm_time_limits]].
- `DependencyNeverSatisfied`: an earlier job in the chain failed, and this one will wait forever.

Read the reason once after submitting. A watcher that only looks at PENDING and RUNNING misses the last two.

**Short time limits start sooner.** On a busy partition a low-priority job starts by backfill, and it must fit its whole
time limit before the next reservation. Ask for about 1.3 to 2 times the measured runtime and resume if it times out.
Asking for fewer GPUs helps too.

**One job, several partitions:** `-p partA,partB` starts on whichever frees up first. It's the safe way to widen the
choice for a job that resumes from a checkpoint ([[cluster_race_workflow]]).
