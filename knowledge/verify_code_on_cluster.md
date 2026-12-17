---
name: verify_code_on_cluster
description: "jobs read the cluster's tree when they start; check the commit there and in the log"
metadata:
  type: feedback
---

A job reads its code and config from the cluster's working tree **when it starts**. Merging to main doesn't put the commit
on the cluster, and pulling later doesn't fix a running job. The failure is quiet: the run uses the old behavior.

Before launching something that depends on a recent change, on that cluster:

```bash
git merge-base --is-ancestor <commit> HEAD && echo present
```

After it starts, find the new setting in the log's printed config. If it isn't there, cancel and relaunch. Check each
cluster separately.

Slurm stores the sbatch script itself at **submit** time and reuses that copy on every requeue. Files the script sources or
runs are read at start. So a fix inside the sbatch file never reaches jobs already queued; a fix in a sourced file does.
