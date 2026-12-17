# Shared knowledge index

One line per note in `~/research-kit/knowledge/`. Read a note before acting in its area. Versions matter: a note describes
what was seen with the versions it names. Add your own notes here, and fix the ones that went stale.

## Slurm

- [Slurm job failure modes](slurm_job_failure_modes.md): instant or silent deaths: 0:53 with no log means a full quota or a bad node; `COMPLETED 0:0` can hide a crash
- [Slurm accounts, partitions, limits](slurm_accounts_partitions_limits.md): how to find what you may use, what `QOSMaxGRESPerUser` means, and why short time limits start sooner
- [Slurm time limits](slurm_time_limits.md): users can usually only lower a job's TimeLimit; a limit above the QOS maximum pends forever
- [Slurm times are cluster-local](slurm_times_are_cluster_local.md): sacct and squeue print the cluster's local time, not UTC
- [sbatch: exec signal-handling wrappers](slurm_batch_exec_for_signals.md): the batch shell dies on SIGTERM, then Slurm kills everything; `exec` a wrapper that must clean up
- [Cluster race workflow](cluster_race_workflow.md): optional: submit the same job to two clusters and cancel the copy that hasn't started
- [Run pool throughput](run_throughput.md): optional: optimize the time until the whole pool of runs is done: smaller jobs start sooner, submit early, shrink if the comparison survives

## Clusters and storage

- [Cluster worktree gotchas](cluster_worktree_gotchas.md): a fresh worktree has no `.env`, may import the other checkout's code, and shouldn't live in a small home quota
- [Verify the code on the cluster](verify_code_on_cluster.md): jobs read the cluster's tree when they start; check the commit there and in the log
- [Job monitoring gotchas](job_monitoring_gotchas.md): watchers fail silently: an ssh error looks like "job gone"; keep state in files and confirm with sacct
- [Storage cleanup rules](storage_cleanup_rules.md): checkpoints only through kit-storage plan then prune; where the space usually goes
- [Expiring scratch storage](expiring_scratch_storage.md): files on purged or TTL storage: what expires when, hidden caps, and links that dangle
- [Home inode quota](home_inode_quota.md): a file-count quota often runs out before bytes; the stock ~/.bashrc guard hides your cache settings from `ssh host '<command>'`
- [Slow checkpoint writes](slow_checkpoint_writes.md): occasional 10 to 20 minute saves can be page-cache stalls on the node, not the file system; O_DIRECT and a longer process-group timeout help
- [ssh config from a Mac](ssh_usekeychain.md): `UseKeychain` makes Linux ssh abort with exit 255; add `IgnoreUnknown UseKeychain`
- [Cloud GPU VM gotchas](gcp_gpu_vm_gotchas.md): Google Cloud GPU VMs: quota vs capacity errors, Spot VMs, shutdown that keeps billing, three environment fixes
- [Newer CUDA on an old driver](cuda_forward_compat.md): run CUDA 13 wheels on an older driver with NVIDIA's cuda-compat package and LD_LIBRARY_PATH, without root
- [Slow NCCL with P2P off](nccl_p2p_off_pcie.md): on PCIe GPUs with `NCCL_P2P_DISABLE=1`, multi-GPU training can be an order of magnitude slower; larger NCCL buffers help a little

## vLLM and models

- [vLLM eval nondeterminism](vllm_eval_nondeterminism.md): two greedy runs of the same model differ; compare against a same-input control before believing a difference
- [vLLM on Blackwell GPUs](vllm_blackwell_flashinfer.md): `Failed core proc(s): {}` on B200: a vLLM/flashinfer version mismatch; set `VLLM_USE_TRTLLM_ATTENTION=1`
- [vLLM serving gotchas](vllm_serving_gotchas.md): garbage text from compiled graphs, LoRAs that serialize, paths with "=", thinking text in answers
- [vLLM original/ downloads](vllm_ignore_patterns_original.md): vLLM's default ignore pattern misses `original/<file>`, so some models download twice; pass `--ignore-patterns 'original/*'`
- [Merging an RL LoRA in bf16](bf16_lora_merge_rounding.md): round-to-nearest bf16 drops much of a small LoRA update; serve the LoRA, merge in fp32, or round stochastically
- [Merge LoRAs on a compute node](merge_lora_on_compute_node.md): run merges as a small batch job, not on the login node; don't set HF_HUB_OFFLINE=1
- [LoRA base path across clusters](lora_base_path_across_clusters.md): "model does not exist" after copying an adapter: adapter_config.json holds the other cluster's base path
- [Left padding and linear attention](gdn_left_padding_leak.md): Gated DeltaNet models (Qwen3.5, Qwen3-Next) at batch size 1 let left padding into the recurrent state in some transformers versions

## SkyRL and wandb

- [SkyRL gotchas](skyrl_gotchas.md): v0.5: defaults aren't classic GRPO, eval sampling resets, port races, Ray socket paths, slow dataloaders
- [SkyRL adaptive KL](skyrl_adaptive_kl.md): the KL controller only runs with `use_kl_in_reward=true`; with the KL loss it's silently ignored
- [SkyRL KL reference model](skyrl_decoupled_kl_ref.md): `trainer.ref.model.path` can differ from the initial policy, and the reference stays frozen
- [wandb history of resumed runs](wandb_resumed_run_history_truncated.md): a run resumed under the same id can lose later steps on the server after it finishes; keep local files
- [wandb says crashed, job runs](wandb_crashed_but_running.md): after a fatal upload error wandb stops syncing while training continues; check Slurm, then `wandb sync`

## How to work

- [Check train/eval match, read outputs](check_train_eval_match_and_read_outputs.md): before a first launch, compare what the reward teaches with what the eval measures; before fixing a bad result, read 20 outputs
- [Composable config flags](composable_config_flags.md): optional style: separate switches for independent choices, not one coarse boolean
- [Only touch your own jobs](ignore_other_jobs.md): the user runs other jobs under the same account; act only on job ids you recorded
- [Subagents never push](subagents_never_push.md): say in every agent prompt: commit on your branch only, no checkout of main, no push, no merge

## Tools and sessions

- [Claude sessions: start and message](sessions_spawn_and_message.md): which sessions keep working when your laptop sleeps, and how they start and message each other
- [pgrep/pkill -f match themselves](pgrep_pkill_f_self_match.md): the pattern also matches the shell that launched it; anchor the pattern or use a PID file
- [Small tooling gotchas](misc_tooling_gotchas.md): shell, git, Slurm, Python and LaTeX traps that each cost someone an hour
