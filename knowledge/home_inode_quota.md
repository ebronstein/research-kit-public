---
name: home_inode_quota
description: "a file-count quota often runs out before bytes; the stock ~/.bashrc guard hides your cache settings from `ssh host '<command>'`"
metadata:
  type: reference
---

Home directories often have a quota on the number of files as well as bytes, and the count runs out first: caches, venvs and
git worktrees are many small files. Check with the site's quota tool, and count with `find ~ -xdev | wc -l`, since quota
tools can lag.

**Why moving the caches "didn't work":** the stock `~/.bashrc` on Debian and Ubuntu returns early for non-interactive
shells (`case $- in *i*) ;; *) return;; esac`). Everything below that line, such as `export UV_CACHE_DIR=...`, doesn't apply to
`ssh host '<command>'`, nor to jobs submitted that way, because a job inherits the environment of the shell that submitted
it and an sbatch script doesn't read `~/.bashrc` itself. Put cache exports **above** the guard, and also in the job script
(or a file it sources).

More robust, in addition:
- uv: `cache-dir = "..."` in `~/.config/uv/uv.toml`, which also survives `sbatch --export=NONE`.
- Symlink `~/.cache/<tool>` to scratch for tools that ignore environment variables.
- `git gc` in large repos turns thousands of loose objects into a few packs.

Set at least `HF_HOME`, `UV_CACHE_DIR`, `PIP_CACHE_DIR`, `WANDB_CACHE_DIR` and, for uv-managed Pythons,
`UV_PYTHON_INSTALL_DIR`. A venv built on a login node whose Python lives in a node-local home silently falls back to another
Python on the compute nodes.
