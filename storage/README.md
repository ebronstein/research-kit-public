# kit-storage: checkpoint registry and reviewed pruning

Project-agnostic. Each project says where its checkpoints are and how they are laid out (`storage.yaml` at the repo
root), and optionally adds an adapter for what only it knows. Skill: `storage-cleanup`.

```bash
kit-storage scan                     # crawl every cluster's units (incremental; --full re-walks)
kit-storage du --by cluster,group    # GB: total / weights / resume-only / other
kit-storage ls --cluster alpha --min-gb 20 [--unpinned]
kit-storage show <unit id>           # per step: GB, loadable, complete, partial, resumable; pins; meta
kit-storage pins
kit-storage plan [--cluster alpha] [--unit ID ...] [--keep-steps all]
kit-storage prune <plan> -v          # DRY RUN on the cluster: guards + exact file list
kit-storage prune <plan> --apply     # type 'delete'; logged to <state>/prune_log.csv, then rescans
kit-storage ttl [--cluster beta] [--days 14]   # TTL units: per-step expiry; WARN/ERROR on pinned ones
kit-storage promote <unit id> --cluster beta [--apply]   # copy a TTL unit to permanent space (needs pins.promote)
kit-storage demote <id or path> ... --cluster beta [--apply]   # move a permanent unit/dir to TTL (needs pins.demote)
kit-storage archive <id or path> ... --cluster alpha [--apply]  # tar to archive space, stub, delete (needs pins.archive)
kit-storage archive [<id or path> ...] --cluster alpha --status # archive job states; logs finished ones
kit-storage restore <id or path> ... --cluster alpha [--apply]  # untar an archived dir back in place
kit-storage ls --archived            # archived units and dirs, and their tars
kit-storage quota | sinks <cluster> [--read]
```

Run it from inside the project's checkout (any worktree; state lives in the main checkout's `state_dir`). It uses
the active venv's python, so activate the project venv when the adapter imports project code.

## Terms

- **unit**: one deletable checkpoint dir (a training run's output dir), found by a glob.
- **step**: a subdir matching the layout's `step_re` (under `step_parent` if set).
- **roles** (globs relative to a step dir): `weights` = what evals load; `resume` = what exists only to resume
  training (optimizer, sharded model, RNG). `resume: ["*"]` means "everything but the weights".
  `loadable` (optional) = the glob that must match a non-empty file for the step to hold a model (default:
  the weights globs; set it when weights include small side files like tokenizers).
- A step is **loadable** when its weights match a non-empty file (a symlinked weights dir counts, but is never
  deleted through), **complete** when `complete_marker` matches a non-empty file (no marker: when loadable),
  **partial** when a marker is set, it is not complete and it has files (an aborted save), and **resumable** when
  complete with resume files.

## Default policy (override in `storage.yaml` `policy:` or per plan)

- Nothing is touched while running / in use, nor until idle `grace_days` (7). TTL storage is skipped.
- **Steps kept whole** (`keep_steps: last_cited_best`): the newest loadable step, every cited/referenced step,
  the best-eval step, steps the training-time policy protects or owns, and the resume point while it is needed.
  Other steps are deleted. `keep_steps: all` never deletes a step.
- **Resume-only files** go wherever weights stay: on every resumable step but the newest; on the newest too once
  the run is verified complete (manifest `training_complete`, or the adapter says so) or tagged `no-resume`.
  A `resumable` tag keeps them all. A step whose resume files are its only model copy (not loadable) keeps them.
- Partial steps lose their resume files.
- **Hard pin** (`pins.keep`, adapter `hard`): every step stays (resume files still go). **Soft pin** (a repo file
  names the unit, adapter `soft`): the unit and its referenced steps stay; other steps follow the policy.
- **Override** `plan --release ID... --cluster C [--keep-step ID:STEP]`: delete named units (or all but some steps)
  in spite of soft pins. Needs the user's explicit OK every time.

## Training-time policy (`ckpt_manifest.json` in the unit)

If the trainer writes `<unit>/ckpt_manifest.json`, the scan reads `run_id`, `training_complete`, `best_eval_step`,
`policy.keep_train_state`, and per checkpoint `owned` / `protected` (schema 1; your trainer
has to write it). Owned steps are the trainer's to prune: the planner never deletes them, and mirrors
`keep_train_state` for their resume files: `all` never strips, `last` keeps the newest one's even after
`training_complete` (a finished run can be continued), `none` strips all once `training_complete`. Protected steps
are kept. `training_complete` means the newest step reached `n_steps`, not that the run may never be continued: set
`drop_latest_resume_when_complete: false` to keep the newest resume state of finished non-owned runs too.

## TTL storage and promote

A unit whose real path starts with one of the cluster's `ttl_prefixes` is `storage=ttl` (typically the unit dir, or an
ancestor of it, is a symlink from permanent space into TTL space). The scan records the oldest
ctime of its files, per unit and per step (`ttl_oldest`; ctime stands in for birth time, which some cleanup jobs
key on and NFS does not show, so dates are upper bounds) and the symlink (`ttl_link`). `plan` skips TTL units.

- `ttl` reports days left per unit: the oldest file, and the oldest file of a step that must stay (newest loadable,
  referenced, best-eval). WARN: a pinned unit (hard/soft, or listed in `pins.promote`) has such a step expiring
  within `--days`. ERROR: a pinned unit already expired (dangling symlink, `status=expired`). `scan` prints the count.
- `promote <id> --cluster C` needs `pins.promote: {id: why}` in storage.yaml (also a soft pin). The agent finds the
  symlink into TTL at or above the unit (below the unit glob's static prefix, never the prefix itself), refuses if a
  file changed in the last `--min-idle-min` (30) or the permanent quota would be exceeded (`perm_quota: {path, gib,
  headroom_gib}` on the cluster, checked with `du`), byte-copies it to `<link>.promote-tmp` (new inodes; symlinks are
  copied as symlinks, absolute ones into the tree re-aimed at the permanent name), verifies file count and bytes,
  then swaps the copy in for the symlink. Paths matching the unit spec's `promote_exclude` globs (relative to the
  link) are not copied; a symlink to their TTL copy replaces them. The TTL original is left to expire. Dry run
  unless `--apply`; logged to `<state>/promote_log.csv`.
- `demote <id or path> ... --cluster C` is the reverse: it moves a permanent unit (or a non-unit dir that matches the
  cluster's `demote_globs`, e.g. exported models) into TTL and leaves a symlink at the old path, so readers keep
  working until the TTL copy expires and `promote` can bring it back. It needs `pins.demote: {id or path: why}` (a
  path is absolute or relative to the cluster's `perm_root`) and the cluster's `perm_root` and `ttl_root`; the TTL
  copy lands at `ttl_root/<path relative to perm_root>`. Refused when the target is a symlink already (no-op if it
  points into TTL), hard-pinned or also in `pins.promote`, running/in use, changed in the last `--min-idle-min`
  (30), named by a live slurm job's submit line (best effort: `sacct`), its TTL destination exists, or the TTL cap
  (`ttl_quota: {path, gib, headroom_gib}`, du) would be exceeded. Copy to `<dest>.demote-tmp`, verify file count and
  bytes, rename into place, swap the original for a symlink, then delete the original. Logged to
  `<state>/demote_log.csv`. The demoted unit then shows as `storage=ttl` and `ttl` warns before a pinned one expires.
  To promote a demoted entry back, move it from `pins.demote` to `pins.promote` first.

## Archive and restore

`archive <id or path> ... --cluster C` moves finished checkpoints off fast storage into an archive filesystem
(often large, capped in number of files, and mounted on login nodes only), one tar per target, and records where each went.

- **Targets**: a unit id, or a path (absolute, or relative to `archive_src_root`) matching the cluster's
  `archive_globs`. Each needs `pins.archive: {target: why}` in storage.yaml (the decision is reviewed in git). A target
  also in `pins.keep` / `promote` / `demote`, hard-pinned, running or in use is refused.
- **Dry run by default**: per target the tar path (`archive_root/<path relative to archive_src_root>.tar`, or
  `.tar.zst` with `archive_compress: zstd`), files / dirs / symlinks, GB, the restore command, and the archive quota
  used now. `--apply` does it.
- **Guards** (agent, right before starting): a real dir (not a symlink) under `archive_src_root`, matching a unit glob
  or `archive_globs`; no file changed in the last `--min-idle-min` (30); no live slurm job's submit line names it
  (`sacct`, best effort); the tar and the stub do not exist yet; the archive root is mounted on this host; no fifos /
  sockets inside; `archive_quota` has room (`gib - headroom_gib` by `du`, and `max_files - files_headroom` entries
  under `path`, since archive filesystems often cap files).
- **On apply** the agent starts ONE detached worker (`setsid`, survives ssh disconnects) on the archive host (the
  cluster's `host`, or `archive_host`) that runs the targets one by one: `tar -b 2048` (1 MiB records) streamed into
  `<tar>.partial` while hashing; check the source did not change during the tar; read the tar back from disk (sha256
  must match, and members + sizes + symlinks must equal the source listing); rename to `<tar>`; write the stub
  `<path>.ARCHIVED.json` (tar, sha256, bytes, file count, date, reason, restore command); append the same record to
  `<archive_root>/kit-archive-index.jsonl` (one file per project on the archive side, so the record survives scratch
  purges); delete the dir. Any failure leaves the source untouched.
- **Jobs** live in `~/.kit-storage/archive-jobs/<job>/state.json` on the cluster (worker logs next to them). The
  command waits `--wait` seconds (60) and prints job states; `archive [targets] --cluster C --status` reads them later
  (all jobs when no targets) and logs finished ones to `<state>/archive_log.csv` (one row per target and action,
  also `restore`) and rescans. A job whose worker died (login-node restart) shows `dead`: re-run `archive --apply`. A
  tar the job already wrote and hashed is then re-verified instead of rewritten; a half-written one is redone.
- **Registry**: `scan` reports a unit whose dir is gone but whose stub exists as `status=archived` (and falls back
  to `archive_log.csv` when the stub is gone too); `show <id>` prints the tar, sha256, reason and restore command;
  `ls --archived` lists archived units and non-unit dirs. `plan`, `du` and `ls` ignore archived units.
- **Restore** `restore <id or path> --cluster C [--apply]`: no pin needed (the tar stays). Finds the tar from the
  stub, the index record or `archive_log.csv`; refuses when the dir exists; extracts into `.<name>.restore-tmp`,
  checks file count and bytes against the record, renames into place, removes the stub, appends `event: restore` to
  the index. By hand: `tar [-I zstd] -b 2048 -xf <tar> -C <parent dir>`. Plain `tar -xf` works too but on
  network filesystems its 10 KiB writes can be tens of times slower than 1 MiB ones.
- Checkpoints barely compress: keep `archive_compress` unset (plain tar) unless a project knows better.

## Safety

The agent (stdlib, Python 3.8+, shipped over ssh) re-checks every action right before deleting: the unit matches
a configured glob; targets are inside the step and not symlinks; the unit's fingerprint equals the plan's (any new
write aborts that unit); drop actions only touch resume paths and need weights to stay; the newest resumable step
is never touched unless the plan marked `drops_resume_point`; partial drops only hit still-partial steps.

## storage.yaml

```yaml
project: my-project
state_dir: .storage                 # in the main checkout; gitignore it
clusters:
  alpha: {host: alpha, python: python3, quota_cmd: "quota -s"}        # host: ssh alias; quota_cmd: your site's tool
  beta:  {host: beta, python: python3, ttl_prefixes: ["/data/ttl/"], ttl_days: 30,   # ttl_days: your site's limit (default 60)
          perm_quota: {path: /data/me, gib: 1000, headroom_gib: 50},   # promote's quota check (du)
          perm_root: /data/me/proj, ttl_root: /data/ttl/me/proj,     # demote: where the TTL copy goes
          ttl_quota: {path: /data/ttl/me, gib: 5000, headroom_gib: 200},  # demote's TTL cap check (du)
          demote_globs: [/data/me/proj/models/exports/*]}               # non-unit dirs demote may move
  # archive (from the login node): where tars go and which source tree they mirror
  #   alpha: {host: alpha, ..., archive_root: /archive/me/proj, archive_src_root: /scratch/me/proj,
  #           archive_globs: [/scratch/me/proj/models/exports/*],          # non-unit dirs archive may take
  #           archive_quota: {path: /archive/me, gib: 3000, headroom_gib: 100, max_files: 100000, files_headroom: 500},
  #           archive_compress: zstd,                                       # optional; default plain .tar
  #           archive_host: alpha}                                          # optional; default host
  # tests / this machine: {transport: local}
layouts:
  upstream:                         # one entry per checkpoint format
    step_re: '^step_(\d+)$'
    step_parent: ""                 # subdir of the unit holding the steps
    weights: [trainable.pt]
    resume: ["*"]
    complete_marker: null
  lora: {step_re: '^step_(\d+)$', weights: [adapter], resume: [train_state.pt]}
units:                              # one entry per (cluster, glob)
  - {cluster: alpha, glob: /scratch/me/proj/outputs/finetune/*, layout: upstream, group: finetune}
  - {cluster: alpha, glob: "/scratch/me/proj/sweep/*/ckpt", layout: lora, id_re: '/([^/]+)/ckpt$'}
policy: {grace_days: 7, keep_steps: last_cited_best, ephemeral_groups: [debug]}
pins:
  keep: {unit-id: "paper fig 3"}    # hard pins
  resumable: [unit-id]              # keep all resume files
  no_resume: [unit-id]              # stopped on purpose: release the resume point (the user's OK)
  promote: {unit-id: "why we keep it"}   # TTL units to copy to permanent space (`promote`); soft pin
  demote: {unit-id: "why TTL is enough", models/exports/x: "superseded"}   # permanent -> TTL (`demote`)
  archive: {unit-id: "dead arm, not in the paper", models/exports/y: "bf16 export of a dropped run"}  # -> `archive`
  ref_globs: ["docs/**/*.md"]       # a unit id named here is a soft pin; ".../<id>/step_N" pins step N
  ref_exclude: []                   # regexes on repo-relative paths
adapter: scripts/storage_adapter.py # optional
sinks:                              # extra non-registry dirs for `kit-storage sinks` (relative to ~ or absolute)
  alpha: [/scratch/me/proj/hf_home, /scratch/me/proj/models/*]
hf_caches:                          # `sinks` reports how much is really freed (nlink=1 blobs)
  alpha: [/scratch/me/proj/hf_home/hub]
```

## Adapter (optional)

A Python file with either or both functions; `units` maps `cluster:path` to the index record (`id`, `path`,
`cluster`, `group`, `steps`, `manifest`, ...), and `ctx` has `repo`, `main`, `cfg`.

```python
def unit_meta(units, ctx):  # -> {key: {...}}; any of:
    # run_id, state ("running"|"finished"|"failed"|"unknown"), complete (True only if verified), in_use (bool),
    # best_eval_step, tags (["resumable", "no-resume"]), purpose, last_activity (epoch seconds)
def pins(units, ctx):       # -> {"hard": {unit_id: [why]}, "soft": {unit_id: [why]}, "ref_steps": {unit_id: [steps]}}
```

Tests: `~/research-kit/storage/tests` (any venv with pytest + pyyaml).
