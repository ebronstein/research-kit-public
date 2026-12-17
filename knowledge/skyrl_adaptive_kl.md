---
name: skyrl_adaptive_kl
description: "the KL controller only runs with `use_kl_in_reward=true`; with the KL loss it's silently ignored"
metadata:
  type: reference
---

SkyRL creates a KL controller (fixed or adaptive) only when `trainer.algorithm.use_kl_in_reward=true`. With `use_kl_loss=true`,
the `kl_ctrl` settings (`type`, `kl_target`, `horizon`) do nothing, and no warning says so. The two modes exclude each other.

- The modes aren't interchangeable. In reward mode the KL is subtracted from the reward and passes through the advantage
  computation, so the same coefficient means something else. `kl_loss_coef` is then the controller's *starting* value.
- The adaptive update is `mult = 1 + clip(kl/target - 1, -0.2, 0.2) * n_steps / horizon`, where `n_steps` is the number of
  *sequences* in the batch (`train_batch_size * n_samples_per_prompt`). Choose `horizon` from that number: with
  `horizon = n_steps` the coefficient moves by up to 20% per step, with ten times that by up to 2%.
- Watch `loss/kl_loss_coef` and `loss/avg_kl` to see that it settles.

Seen in late-2025 versions; check `get_kl_controller` in yours.
