---
name: merge_lora_on_compute_node
description: "run merges as a small batch job, not on the login node; don't set HF_HUB_OFFLINE=1"
metadata:
  type: reference
---

Merging a LoRA into an 8B model takes a couple of minutes on a compute node, even on the CPU (about 64 GB of RAM, 8 cores).
On a login node it's slow and disturbs everyone else. Submit it as a batch job with `HF_HOME` set to the shared cache.

`HF_HUB_OFFLINE=1` can make the load fail with `OfflineModeIsEnabled` although the base model is fully cached, because some
code paths still ask the Hub for model info. Leave it unset if the node has internet access.

Check the precision: [[bf16_lora_merge_rounding]].
