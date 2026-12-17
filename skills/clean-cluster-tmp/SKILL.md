---
name: clean-cluster-tmp
description: Delete /tmp files/dirs on Slurm cluster nodes that are owned by the user, older than a threshold (default 24h), and not currently in use. The login node is cleaned directly; each compute node through a small no-GPU Slurm job. Use when /tmp is full or out of quota on cluster nodes.
argument-hint: "<cluster> [nodes...] [--older-than-hours N] [--dry-run] [--partition NAME] [--skip-login]"
allowed-tools: Bash
---

Delete `/tmp` entries on a cluster's nodes that are **owned by the user**, **older than a threshold** (default 24h),
and **not currently in use**. Arguments: **$ARGUMENTS**

The companion script `clear_tmp_node.sh` (next to this SKILL.md) runs *on* a node and does the selection and deletion.
This skill gets it onto each node.

## Step 1: Parse arguments

- `<cluster>`: a name from `KIT_CLUSTERS` in `~/.config/research-kit/env`. `HOST` is its `KIT_HOST_<cluster>`. With one
  configured cluster it's optional. If none is configured, ask for the ssh host.
- `nodes...`: compute nodes to clean, in priority order, as `sinfo -N` names them. If none are given, propose the nodes
  where the user's recent jobs ran (`sacct -u $USER -X -S now-7days -o NodeList%40`) and confirm.
- `--skip-login`: leave out the login node (cleaned by default).
- `--older-than-hours N`: age threshold (default `24`); `OLDER_MIN = N*60`.
- `--dry-run`: report without deleting (`DRYRUN=1`, else `0`).
- `--partition NAME`: partition for the small job. Default: the cluster's default partition. Add the account (`-A`) or
  QOS the user's profile says this cluster needs.

## Step 2: Where you are running

If you're on the cluster, run the commands below as they are, without the `ssh $HOST` wrapper. Otherwise go through
`ssh $HOST`; the node script is read from the local copy and piped over stdin, so nothing needs copying first. `SCRIPT`
is the absolute path of `clear_tmp_node.sh`.

## Step 3: Clean

**Login node** (no Slurm):

```bash
ssh "$HOST" "bash -s -- $OLDER_MIN $DRYRUN" < "$SCRIPT"
```

**Each compute node**, one at a time. Run the script as a small Slurm job on the node:

```bash
ssh "$HOST" "srun --job-name=tmpclean --nodelist=<node> --nodes=1 --ntasks=1 --cpus-per-task=1 --mem=1G \
  --time=00:30:00 --immediate=120 bash -s -- $OLDER_MIN $DRYRUN" < "$SCRIPT"
```

`--immediate=120` gives up after two minutes if the node is full; report that node as skipped. The script prints usage
before and after, the candidate, in-use and to-delete counts, and `DONE`.

If the cluster gives each job a private `/tmp` (`scontrol show config | grep -i jobcontainer`), the job sees only its own
`/tmp` and there's nothing to clean this way: say so and stop.

## Step 4: Report

Give a table per node: candidates older than the threshold, in use (kept), deleted, and `/tmp` usage before → after.
Name the nodes that were skipped, and any where usage rose (a running job is writing). Confirm no `tmpclean` job remains
(`squeue -u $USER -n tmpclean`).

## Safety notes

- Only entries **owned by the running user** are ever candidates.
- "In use" comes from `lsof`, which maps open files (including mmap'd ones) to their top-level `/tmp/<entry>`. An open
  entry is kept even if old. Without root, `lsof` sees only your own processes. `lsof` must exist on the node; the script stops if it doesn't.
- Age is the entry's own mtime, and writing deep inside a directory doesn't update it. Keep the threshold longer than
  your longest job, or use `--dry-run` first: it prints a sample of what would be removed.
