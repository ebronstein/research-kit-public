# wt-ledger: unsaved work in side worktrees

Parallel Claude sessions each work in their own git worktree. Work gets lost when a
session is archived, or a new one starts, before its changes are merged into main or
copied out. `wt-ledger` keeps one view of that state, and hooks show it at the moments
it matters.

## The ledger

```bash
wt-ledger              # table for the repo containing cwd
wt-ledger --all        # every repo directly under ~ with side worktrees
wt-ledger --here       # one line for this worktree; exit 1 if it has unsaved work
wt-ledger --summary    # <=7 lines on OTHER worktrees with unsaved work
wt-ledger backup --all # snapshot unsaved work now (the cron does this daily)
```

Verdicts:

| verdict | meaning | usual action |
|---|---|---|
| `merge` | commits not in main (`git cherry`, so rebased or cherry-picked commits count as merged; squash merges do not) | merge into main + push |
| `commit` | uncommitted edits to tracked files | commit, then merge |
| `untracked` | untracked, non-ignored files (outputs, notes, plots) | commit, or copy to the main checkout |
| `orphan` | branch with unmerged commits whose worktree is gone (tip < 14 days old; older ones are counted only) | merge or delete the branch |
| `ok` | nothing to save | `git worktree remove` |
| `main` (+`push`) | the main checkout (+ commits not on origin) | push |

Ignore worktrees with path globs in `~/.config/wt-ledger/ignore` (one per line).

## Hooks (`~/.claude/hooks/wt_guard.py`, registered by `install.sh`)

- **Stop** (end of each Claude reply, not each tool call), only in a side worktree with
  unsaved work: shows the user a one-line `⚠ branch: …` warning every reply. It also
  blocks Claude (making it report the state and ask merge / copy / remove / leave) the
  first time in a session, then at most once every 4 h. While the work is in progress,
  Claude answers the block in one line. To change the interval, set `BLOCK_EVERY_H`.
- **SessionStart** (startup only): adds `wt-ledger --summary` for the session's repo to
  the context, so a new session knows which other branches hold work not in main.
- **SessionEnd**: appends the session's worktree state to
  `~/.local/state/wt-ledger/session_end.jsonl` and snapshots its unsaved work (see
  Backups).

In the Claude desktop app (Code tab, checked November 2026):
- The Stop hook's block works there: the session reported its untracked file and asked
  the merge / copy / remove question.
- Archiving a session fires SessionEnd (`reason: "other"`) right away, so the snapshot is
  taken at archive time.
- Archiving kept a worktree that had an untracked file on disk (the app keeps worktrees
  with uncommitted changes and removes clean ones). A clean worktree's unmerged commits
  are protected by its branch, plus the `refs/wt-backup/` pin from the cron.

Errors never fail a session; they go to `~/.local/state/wt-ledger/hook_errors.log`.

## Daily cron (02:30, optional)

`install.sh --with-cron` adds it. It writes `wt-ledger --all` to `~/.local/state/wt-ledger/report.md`, then runs
`wt-ledger backup --all`.

## Backups (`~/.local/state/wt-ledger/backups/<date>/<repo>__<worktree>/`)

For each side worktree with unsaved work:
- `uncommitted.diff`: `git diff --binary HEAD` (apply with `git apply`)
- `untracked.tar.gz`: untracked, non-ignored files (skips files > 50 MiB and anything
  past 500 MiB per worktree; the skipped files are listed in `meta.json`)
- `meta.json`: branch, HEAD, file lists

A snapshot is skipped when the content matches the latest one. Snapshots are kept for
14 days. Unmerged branch tips are pinned locally as `refs/wt-backup/<branch>`, so their
commits survive `git branch -D` and gc (never pushed). Restore with
`git branch <name> refs/wt-backup/<branch>`, and list them with
`git for-each-ref refs/wt-backup`. Pins are never pruned automatically (they are just
refs). Drop one with `git update-ref -d refs/wt-backup/<branch>`.
