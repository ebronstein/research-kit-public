---
name: gdn_left_padding_leak
description: "Gated DeltaNet models (Qwen3.5, Qwen3-Next) at batch size 1 let left padding into the recurrent state in some transformers versions"
metadata:
  type: reference
---

Models with recurrent layers (Gated DeltaNet: Qwen3-Next, Qwen3.5 and similar) must not feed padding tokens into the
recurrent state. In the transformers versions we used, the function that zeroes padding (`apply_mask_to_padding_states`) did so
only when the batch size was above 1. A trainer that uses micro-batch 1 with padding to the batch's longest prompt then got
wrong log-probabilities.

**Symptom in RL:** the KL between rollout and training log-probabilities is many times higher than for other models, and only
on samples that have padding.

**Diagnose:** group per-sample KL by the number of left-padding tokens. If it's near zero without padding, this is it. Do
that before blaming dtype or stale weights.

**Fix:** apply the mask at batch size 1 too (patch the function), or don't pad. Any forward pass at batch size 1 with left
padding needs it, including evaluation. Packing several samples into one row is unsafe for these models as well, unless the
state is reset between them.
