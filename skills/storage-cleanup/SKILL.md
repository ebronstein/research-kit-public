---
name: storage-cleanup
description: Audit and free cluster storage for the current project with kit-storage. Checks quota and live jobs, scans the project's checkpoint units, makes a reviewed prune plan (default keeps the last, cited and best-eval steps; resume-only state goes once a run is done), sizes non-registry space (HF/uv caches, logs, model copies), and writes a ranked proposal (certain junk vs needs your OK) with GB per item. Use when a quota is "almost full", jobs died with no traceback at once, before a big launch batch, or when asked what can be deleted.
argument-hint: "[cluster] [--apply-certain]"
allowed-tools: Bash, Read, Write
---

Free cluster storage safely for the project in the current checkout. Arguments: **$ARGUMENTS** (default: every cluster in
`storage.yaml`).
Engine docs: `~/research-kit/storage/README.md`. Known sinks and past lessons:
`~/research-kit/knowledge/storage_cleanup_rules.md`. Project rules: the project's `docs/storage.md` (read it first if
present; it overrides this skill where they differ). If the project has no `storage.yaml`, stop and offer to write one
(see the README's example) instead of deleting by hand.

## Hard rules

- Checkpoints are deleted ONLY through `kit-storage plan` → `kit-storage prune`. Never a hand-written `rm`.
- Overrides need the user's explicit OK **every time**, naming units and GB: `plan --release`, tagging `no-resume`,
  dropping a duplicate model copy, anything another project or person owns.
- Only touch your own projects' files. Another project's dirs: report only.
- Claude Code's permission mode may block bulk deletes over ssh: prepare the dry run and the exact command, then ask.
- Before any override, check `squeue` on that cluster: pending jobs may load the target.

## Step 1: Quota and live jobs (1 min)

```bash
kit-storage quota
ssh <host> 'squeue -u $USER -h -o "%i %T %j"'   # <host>: KIT_HOST_<cluster> in ~/.config/research-kit/env
```
Quota tools can lag behind deletes, by up to an hour on some file systems. Aim for < 85%: a full quota kills every running job at once.
Pending jobs that resume from a checkpoint: that unit is in use (say so in the proposal; the adapter may already
mark it `in_use`).

## Step 2: Registry plan (a few min)

Activate the project venv if its adapter imports project code, then from the project checkout:
```bash
kit-storage scan --cluster <cluster>
kit-storage du --by cluster,group,pinned
kit-storage ls --cluster <cluster> --min-gb 10
kit-storage plan --cluster <cluster>             # default policy; prints GB per action kind and what stayed and why
kit-storage prune <plan> -v | less               # dry run ON the cluster: guards + exact files
```
Read the untouched buckets: `in-grace` (idle < grace_days), `running`/`in-use`, `pinned`/`referenced`,
`nothing-to-prune`. For big units with no actions, `kit-storage show <id>`: an unfinished run keeps its resume point
until it is verified complete, resumed elsewhere, or tagged `no-resume` (the user's call).

## Step 3: Non-registry space (start early, read 10-20 min later)

```bash
kit-storage sinks <cluster>        # detached du of the project's `sinks:` + caches
kit-storage sinks <cluster> --read
```
Use the knowledge note's table for each kind of sink (HF hardlinks free nothing, uv cache lock, slurm logs gzip,
duplicate model copies).

## Step 4: Proposal

A table in two groups, GB per row, smallest risk first:
1. **Certain junk**: the default plan (resume-only state of finished runs, uncited intermediate steps, partial saves),
   old logs (gzip), caches that are safe to prune. Apply the plan with `echo delete | kit-storage prune <plan> --apply`
   if `--apply-certain` was given or the user already approved this category; otherwise give the exact command.
2. **Needs the user's OK**: releases, `no-resume` tags, model copies, other projects. Name units/paths, GB, why each is safe.
Show projected quota after each group.

## Step 5: Record

Append a dated entry (freed, refused, new gotchas) to the project's storage memory or `docs/storage.md` log.
Cross-project lessons go into `~/research-kit/knowledge/storage_cleanup_rules.md`, then
`kit-sync "<message>" knowledge/storage_cleanup_rules.md`.
