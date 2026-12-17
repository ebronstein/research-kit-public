---
name: cluster_race_workflow
description: "optional: submit the same job to two clusters and cancel the copy that hasn't started"
metadata:
  type: feedback
---

For time-sensitive runs, when you have access to more than one cluster and their rules allow it: submit the same job to
both and cancel the other copy as soon as one starts.

- Record both job ids when submitting, and cancel only ids you recorded.
- Before cancelling, check that the winner is really RUNNING and its log is clean for a couple of minutes: a bad node can
  kill it at once.
- Never cancel a running copy for a pending one that "should" finish sooner. Start estimates ignore per-user GPU caps, so
  the pending copy may not fit at all.
- **Never race a job that resumes from a checkpoint.** Both copies would write to the same checkpoint directory. Submit one
  job that lists several partitions instead (`-p partA,partB`). `--dependency=singleton` doesn't help: it's
  first-in-first-out, so a later copy never overtakes a stuck earlier one.
- When comparing wall-clock time between methods, keep the compared runs on the same hardware.
