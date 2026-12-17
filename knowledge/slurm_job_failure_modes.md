---
name: slurm_job_failure_modes
description: "instant or silent deaths: 0:53 with no log means a full quota or a bad node; `COMPLETED 0:0` can hide a crash"
metadata:
  type: reference
---

**FAILED, elapsed 0:00, exit code 0:53, no .out/.err at all:** the job died before its script ran. Two causes:
1. **Full quota.** slurmd can't create the log files, so every job dies at start, including queued jobs hours later.
   Confirm with a real write, because quota tools lag: `dd if=/dev/zero of=<log dir>/test.bin bs=1M count=50`. After any
   quota incident, look for more of these in `sacct`.
2. **Broken node.** Submit a known-good job to the same node. If it also dies at once, avoid the node
   (`--exclude`) and tell the admins.

Don't debug the command's arguments when there are zero logs.

**Other silent deaths**
- Quota filled mid-run: the log just stops, GPUs may stay busy for a while, and the job fails at the next checkpoint save,
  often with no traceback. When several unrelated jobs die together, check the quota first.
- Node-local `/home` or `/tmp` with its own per-user quota: jobs report zero GPUs or exit with "Disk quota exceeded" on a
  node that looks idle. Keep `HF_HOME`, uv caches and `TMPDIR` on shared storage.
- **Host memory**, not GPU memory: `OUT_OF_MEMORY` in `sacct`, "worker unexpectedly exits" from Ray. Each FSDP rank may
  load the full checkpoint on the CPU, and the reference model does it again, so host RAM need is several times the
  model's fp32 size.
- A hang: the job is RUNNING, but the log hasn't changed for hours and GPU use is 0% or lopsided. Status-only watchers
  miss it, so also watch the log's mtime. `srun --jobid <id> --overlap py-spy dump --pid <pid>` shows where it's stuck.

**`sacct` says `COMPLETED 0:0` but it crashed:** the script caught the exception or a pipe hid the exit code. Read the
end of the log, or look for the trainer's own "training completed" line. Never delete a run's newest full checkpoint on
the strength of the Slurm state alone.

**Wrapping an sbatch script loses its `#SBATCH` lines.** If `wrapper.sh` execs `train.sh`, only the wrapper's directives
count. A job that silently gets 1 CPU can make Ray hang forever before the first engine starts. Pass the resources again.

**A multi-node `--nodelist=a,b,c` means all of them**, not "any of these": the job asks for three nodes. Use `--exclude`
on the others instead.

Related: [[job_monitoring_gotchas]], [[storage_cleanup_rules]].
