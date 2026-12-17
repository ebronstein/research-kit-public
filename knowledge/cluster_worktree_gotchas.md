---
name: cluster_worktree_gotchas
description: "a fresh worktree has no `.env`, may import the other checkout's code, and shouldn't live in a small home quota"
metadata:
  type: reference
---

Several sessions and running jobs often share one checkout on a cluster. Pulling, switching branches or stashing there
breaks the others, so work in a side worktree. What goes wrong, none of it obvious:

1. **No `.env`.** It's untracked, so a fresh worktree has none, and the job dies seconds after starting with a missing API
   key, often after hours in the queue. Right after creating the worktree: `cp -p <main checkout>/.env <worktree>/`. Use
   the `.env` from *that cluster's* checkout: one from another machine carries the wrong `HF_HOME` and paths.
2. **The wrong code is imported.** An editable install points at the main checkout. Set `PYTHONPATH=<worktree>` and check
   `python -c "import <pkg>; print(<pkg>.__file__)"`. With `python -m`, the current directory comes *before* `PYTHONPATH`,
   so running from the main checkout ignores it: `cd` to the worktree, or use `python -P`.
3. **Data paths.** If the config derives data paths from a hardcoded project directory, the data must be there, not next to
   the worktree. Otherwise the job fails on a missing file after it got its GPUs.
4. **Submodules and vendored repos.** Git refuses to touch a submodule path that is a symlink, so `git reset --hard` aborts
   and leaves the old commit. Use a real copy. Check `git log --oneline -1` after every update.
5. **File-count quotas.** A worktree is thousands of files. Put it on scratch, not in a home directory with an inode quota
   ([[home_inode_quota]]).
6. **Updating a worktree under running jobs.** A job still reading a script from it can fail with "Stale file handle", and
   jobs that start in between see half-updated code. One checkout per commit is safest.

Remove a worktree with `git worktree remove` once its work is merged.
