---
name: slurm_time_limits
description: "users can usually only lower a job's TimeLimit; a limit above the QOS maximum pends forever"
metadata:
  type: reference
---

- **Raising a running job's `TimeLimit` is an operator privilege** (`Access/permission denied`). Some sites refuse even
  lowering it. Get `--time` right at submit, or plan to resume from a checkpoint.
- **Project the wall time early** from logged steps and run time, not from the progress bar, which can be badly off in the
  first steps. Per-step time also depends on neighbours on the node, so recompute when they leave.
- **A limit above the QOS maximum** is accepted by `sbatch` and then waits forever with reason
  `QOSMaxWallDurationPerJobLimit`, even when the partition itself allows more. See the maximum with
  `sacctmgr show qos format=name,maxwall`. Fix in place where the site allows it:
  `scontrol update JobId=<id> TimeLimit=<days>-00:00:00` keeps the job's place in the queue.
