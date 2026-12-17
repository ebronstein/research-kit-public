---
name: gcp_gpu_vm_gotchas
description: "Google Cloud GPU VMs: quota vs capacity errors, Spot VMs, shutdown that keeps billing, three environment fixes"
metadata:
  type: reference
---

Seen on Google Cloud; check current docs and prices before relying on details. This costs money, so get the user's OK.

- **No quota and no capacity look alike.** Both can show `ZONE_RESOURCE_POOL_EXHAUSTED`, and some GPU types just say
  "Internal error". Read the quota first. On-demand and Spot quotas are separate metrics.
- **Don't stop a healthy Spot VM.** You give up its capacity and may not get it back, and its disk is tied to the zone. Set
  the run-time limit correctly when creating it. Check what your start command does to that limit on a restart.
- **Make sure the VM really stopped.** Confirm with `gcloud compute instances list`: a shutdown from inside may leave
  it running and billed. VMs with local SSDs need an extra flag (`--discard-local-ssd`) to stop.
- **Environment fixes for multi-GPU training:** set `GLOO_SOCKET_IFNAME` (very long host names break vLLM and Gloo startup
  with "File name too long"), and if NCCL fails to initialize a network plugin on a single node, set `NCCL_NET=Socket` and
  take the vendor plugin's directory out of `LD_LIBRARY_PATH`.
- A VM without an external IP needs Cloud NAT in its region to reach the internet.
- There's no Slurm to requeue you: see "Spot VMs" in `~/docs/preemptible_jobs.md`.
- Third-party price lists can be far off for Spot GPUs. Use the official pricing.
