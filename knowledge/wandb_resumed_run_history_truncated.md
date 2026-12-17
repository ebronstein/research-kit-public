---
name: wandb_resumed_run_history_truncated
description: "a run resumed under the same id can lose later steps on the server after it finishes; keep local files"
metadata:
  type: reference
---

**Symptom:** a run is killed and resumed under the same wandb id (`resume=allow`). Some time after it finishes,
`scan_history()` returns only the steps of the first attempt, although the summary still shows the final step. The charts follow
the truncated history. It doesn't happen every time, and we don't know the cause. Runs that never resumed weren't affected.

The client also drops the steps that the resumed attempt replays, because steps must increase.

**Recover:** the local `run-<id>.wandb` file of each attempt holds every row it logged. Parse it and merge with the server's
rows in the analysis. Don't sync it into the same id.

**Avoid:** if you need the history, give each attempt its own wandb id in one group and join them by step in the analysis. Keep
local `.wandb` files until you've checked the server's copy after the run has finished.
