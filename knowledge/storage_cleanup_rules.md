---
name: storage_cleanup_rules
description: "checkpoints only through kit-storage plan then prune; where the space usually goes"
metadata:
  type: reference
---

Engine: `kit-storage` (`~/research-kit/storage/README.md`), skill `storage-cleanup`. Each project has a `storage.yaml`.

**Rules**
- Near a quota: stop launching, look at what *you* created, and delete only what is certainly unnecessary. Ask the user
  before anything else, and before doing something that would exceed the quota. A full quota kills every running job.
- Checkpoints go only through `kit-storage plan` and `prune`. Read the plan's steps and reasons before `--apply`.
- Overrides (releasing pinned units, giving up a resume point, deleting merged models or duplicate copies) need the user's
  OK every time.
- A crashed run's newest *complete* step is its resume point. A partial save that is newer isn't.
- Aim to stay below about 85%. Several sessions that each size their own jobs can fill a quota together.

**Where the space usually goes**

| What | Notes |
|---|---|
| Optimizer and sharded model state | Often several times the weights. Only needed to resume; drop it once a run is verified complete |
| Hugging Face cache in two places | Often hardlinks to the same data: deleting one copy frees nothing. Only blobs with link count 1 count |
| Duplicate model files in one repo | Some repos ship an `original/` copy: see [[vllm_ignore_patterns_original]] |
| uv cache | Can be tens of GB. `uv cache prune` waits for a lock while any job is inside `uv run`; don't force it |
| Slurm logs | Compress well; RL logs can exceed 1 GB each |
| LoRA sync directories left by killed jobs | Preempted jobs never run their exit traps |
| Merged full models | Can be rebuilt from the LoRA in minutes |

**Instead of deleting,** `kit-storage demote` moves a unit to expiring storage and leaves a symlink, and
`kit-storage archive` tars it to archive space, verifies it and leaves a note on how to restore it. See
[[expiring_scratch_storage]].
