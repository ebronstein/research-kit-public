---
name: bf16_lora_merge_rounding
description: "round-to-nearest bf16 drops much of a small LoRA update; serve the LoRA, merge in fp32, or round stochastically"
metadata:
  type: reference
---

Merging a LoRA (`W + scale * B @ A`) and saving in bf16 rounds each weight to the nearest bf16 value. RL updates are often
smaller than half a bf16 step for most weights, so those weights come out **unchanged**, and the merged model loses much of
what training did. `merge_and_unload()` followed by a bf16 save does this, with no error.

**Options**
- Serve the LoRA on the unmerged base model.
- Keep the merged weights in fp32.
- Merge in fp32 and cast to bf16 with seeded **stochastic rounding** (round up or down with probability proportional to the
  distance), which keeps the update on average. In our test this was the closest of the bf16 options to the exact model.

**Check:** compare per-token log-probabilities of the merged model with an exact fp32 model on a few long texts. SFT updates
are usually larger and lose less, but check them too.

Related: [[merge_lora_on_compute_node]].
