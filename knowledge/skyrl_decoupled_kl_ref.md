---
name: skyrl_decoupled_kl_ref
description: "`trainer.ref.model.path` can differ from the initial policy, and the reference stays frozen"
metadata:
  type: reference
---

`trainer.ref.model.path` defaults to the policy's path but can be set on its own. So you can start from one model and regularize
toward another, which separates the effect of the initialization from the effect of the regularizer.

- The reference is loaded as a plain Hugging Face model, without LoRA. Merge an adapter first
  ([[bf16_lora_merge_rounding]]).
- `trainer.update_ref_every_epoch` defaults to false, so the reference stays fixed for the whole run.
- The reference model is loaded whenever `use_kl_loss` or `use_kl_in_reward` is on, even with a coefficient of 0. A run with
  coefficient 0 pays the same memory and time.
