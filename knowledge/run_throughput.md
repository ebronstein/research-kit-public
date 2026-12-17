---
name: run_throughput
description: "optional: optimize the time until the whole pool of runs is done: smaller jobs start sooner, submit early, shrink if the comparison survives"
metadata:
  type: feedback
---

When planning a set of training runs, optimize the time until the whole set is done, not each run on its own.

- Jobs asking for fewer GPUs usually start much sooner, and the queue wait can dominate.
- Track queue wait, seconds per step, and the projected end of the last run. Say so when that's too late.
- If runs are too slow, shrink them: fewer GPUs, steps, samples per prompt, or a smaller batch. That's fine when the
  comparison that matters is within the project, under identical settings. Don't shrink if things already run fast enough.
- Submit approved runs right away, most important first: time in the queue builds priority on many sites.
- Keep the arms you compare on the same hardware for any wall-clock metric.
