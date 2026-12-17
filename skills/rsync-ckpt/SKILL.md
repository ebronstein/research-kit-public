---
name: rsync-ckpt
description: Rsync one or more checkpoints between your configured clusters and, optionally, other SSH hosts. Detects source from each path prefix; destinations chosen via --to. Syncs only policy/huggingface and policy/lora_adapter by default, and processes multiple checkpoint paths in parallel.
argument-hint: "<ckpt_path>... [--all] [--dry-run] [--jobs N] [--to <clusters-or-hosts>]... [--base <path>]"
allowed-tools: Bash
---

Sync one or more checkpoints between the user's clusters and, optionally, other SSH hosts. Arguments: **$ARGUMENTS**

## Path conventions

Clusters come from `~/.config/research-kit/env`: for each name in `KIT_CLUSTERS`, the project lives at
`<KIT_ROOT_name>/<project>` on ssh host `KIT_HOST_name`. Set `KIT_HOSTNAME_name` if you run this on the clusters
themselves. The script stops with a clear message if they aren't set; help the user fill them in.

`<project>` is `$CKPT_PROJECT` if set, else the name of the current git repo (run from the project checkout, or export
`CKPT_PROJECT=<name>`).

The **source** cluster is inferred from the path prefix, so always give the full source path.

The script needs bash 5.1 or newer on the machine where it runs.

## Step 1: Parse arguments

Extract from $ARGUMENTS:
- `<ckpt_path>` — one or more source checkpoint directories (required). Give the step directory that directly
  contains `policy/` (such as `.../global_step_100`): with any other directory the default filter copies nothing, without an
  error
- `--all` — include all files (optional; default: huggingface + lora_adapter only)
- `--dry-run` — preview without copying (optional)
- `--jobs N` — maximum number of checkpoint paths to sync in parallel (optional; default: 4)
- `--to <dest>` — destination cluster(s) or raw SSH host(s). Repeatable
  (`--to alpha --to my-vm`) or comma-separated (`--to alpha,beta`). If omitted,
  defaults to all configured clusters other than the source. The source cluster is rejected.
- `--base <path>` — required for any custom `--to` host. The relative path under the
  source base is appended to this destination base.

If no ckpt_path is provided, ask the user for it.

## Step 2: Run the sync script

```bash
bash ~/.claude/skills/rsync-ckpt/rsync_ckpt.sh [--all] [--dry-run] [--jobs N] [--to <clusters-or-hosts>]... [--base <path>] <ckpt_path>...
```

The script handles everything:
1. Derives the destination path(s) by swapping the base prefix
2. Detects whether the current host is one endpoint (by `KIT_HOSTNAME_<name>`)
3. If the current host is the source or destination and the other endpoint is SSH-reachable, rsyncs directly
4. Otherwise, stages through the current host via a local temp dir
5. If multiple checkpoint paths are provided, runs them in parallel with up to `--jobs` workers

### Examples

| Goal | Command |
|------|---------|
| alpha → every other cluster | `rsync_ckpt.sh <alpha_path>` |
| alpha → beta only | `rsync_ckpt.sh --to beta <alpha_path>` |
| alpha → a host that isn't configured | `rsync_ckpt.sh --to my-vm --base /workspace/<project> <alpha_path>` |
| several checkpoints in parallel | `rsync_ckpt.sh --to beta --jobs 4 <alpha_path1> <alpha_path2>` |

The default filter expects SkyRL's checkpoint layout and keeps only:
- `policy/huggingface/` — tokenizer, config, chat template
- `policy/lora_adapter/` — LoRA weights (`adapter_model.safetensors`, `adapter_config.json`)

`--all` includes the large `.pt` FSDP shards (`model_*`, `optim_*`, `extra_state_*`), `data.pt`, and `trainer_state.pt`.

### Routing behavior

- Running on the source host: if the destination is SSH-reachable, the script syncs source-local → destination-remote directly.
- Running on the destination host: if the source is SSH-reachable, the script syncs source-remote → destination-local directly.
- Running on any other host, or if the other endpoint is not SSH-reachable: the script falls back to a staged transfer through the current host.
- When multiple checkpoint paths are given, each path is handled independently, so one failure does not stop other queued paths from starting.

## Step 3: Report result

On success, report the destination path(s). On error, show the relevant rsync error and suggest fixes (e.g., SSH connectivity, disk space, missing source path).
