---
name: ignore_other_jobs
description: "the user runs other jobs under the same account; act only on job ids you recorded"
metadata:
  type: feedback
---

The user, and other Claude sessions, run jobs under the same username. An unfamiliar job isn't an anomaly: don't investigate,
report or cancel it. Record the job ids that your own `sbatch` calls print, and only ever `scancel` those.
