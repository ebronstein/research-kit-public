---
name: slow_checkpoint_writes
description: "occasional 10 to 20 minute saves can be page-cache stalls on the node, not the file system; O_DIRECT and a longer process-group timeout help"
metadata:
  type: reference
---

**Symptom:** checkpoint saves normally take seconds, but a few take many minutes, and sometimes a rank hits the
process-group timeout in a barrier and kills the run.

**One cause that isn't the file system:** the node's memory is full of page cache from other jobs. A buffered `write()` then
spends its time in the kernel reclaiming and compacting memory. Signs: the writing thread uses 100% system CPU inside
`write()`, the node has almost no free memory but a lot of reclaimable cache, and `/proc/pressure/memory` is high. It passes
on its own, and the same node is fast later.

**Fix**
- Write large files with `O_DIRECT` (page-aligned buffer of tens of MB, buffered tail, fsync at the end). It skips the page
  cache and is as fast as buffered writes when the node is healthy.
- Raise the timeout so one slow save can't kill the run. In SkyRL: `SKYRL_WORKER_NCCL_TIMEOUT_IN_S` (default 600).

**Measure on a compute node.** Login nodes often mount the same storage with slower options. Small writes are much slower
than large ones on network file systems: use `dd bs=1M`, and `tar -b 2048` when creating or extracting archives.
