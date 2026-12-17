---
name: skyrl_gotchas
description: "v0.5: defaults aren't classic GRPO, eval sampling resets, port races, Ray socket paths, slow dataloaders"
metadata:
  type: reference
---

Seen with SkyRL v0.5.0. Check the version you use.

**Configuration**
- **The defaults aren't classic GRPO.** `trainer.algorithm.policy_loss_type` is `dppo`, `grpo_norm_by_std` is false and
  `loss_reduction` is `prompt_mean`. Set all of them explicitly when reproducing something.
- **Overriding one `generator.eval_sampling_params.*` field resets the others** to generic defaults (temperature 1.0, 1024
  tokens). Set every field you rely on.
- **LoRA forces `enforce_eager=false`.** Use the same setting in a full fine-tune you compare with.
- `max_input_length` below the default `trainer.max_prompt_length` fails validation. Lower both.

**Rewards**
- **Responses passed to `env.step` include the text of special tokens**, such as a trailing `<|endoftext|>`. A grader that
  reads to the end of the line then marks correct answers wrong. Strip trailing `<|...|>` before grading.

**Startup**
- **Two jobs on one node can pick the same port.** SkyRL searches upward from fixed start ports and releases the port just
  before the server binds it. Derive the start ports from the job id:
  `export SKYRL_VLLM_START_PORT=$((20000 + SLURM_JOB_ID % 9 * 1000))` and
  `generator.inference_engine.router_init_kwargs.prometheus_port=$((30000 + SLURM_JOB_ID % 25 * 100))`.
- **Ray's socket path has a 107-byte limit.** If the job's temp directory is deep, set `RAY_TMPDIR=/tmp/r$SLURM_JOB_ID`. Set
  `RAY_ADDRESS=local` so it doesn't attach to another job's Ray.
- **vLLM health timeout:** raise `SKYRL_WAIT_UNTIL_INFERENCE_SERVER_HEALTHY_TIMEOUT_S` (default 600) if cold starts are slow.
- **Dataloader workers:** the default spawns 8 workers at every eval and epoch, and each one re-imports torch. On a slow shared
  file system that takes many minutes. Set `data.dataloader.num_workers=0`; prompt data is small.
- **Imports from a venv on network storage** can be ten times slower. Unpacking a packed venv to the node's local disk at job
  start can pay off.

**Installing**
- vllm-router is required, and its prebuilt wheel needs glibc 2.35. On older systems build it from source (Rust, protoc,
  clang) or use a container.
- As a git dependency, uv ignores SkyRL's own `[tool.uv]` section (indexes, sources, overrides). Copy them into your project
  and pin transitive packages to SkyRL's lock file.
- The `examples/` directory isn't part of the package. Keep a checkout at the same tag.

Related: [[skyrl_adaptive_kl]], [[skyrl_decoupled_kl_ref]], `~/docs/preemptible_jobs.md`.
