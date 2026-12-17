---
name: subagents_never_push
description: "say in every agent prompt: commit on your branch only, no checkout of main, no push, no merge"
metadata:
  type: feedback
---

A subagent that wants to get code onto a cluster reaches for `git push`, and the checkout it works in may be on `main`. The
result can be unreviewed work on the shared main branch.

Every prompt for an agent that touches git says: commit only on your own worktree's branch; never `git checkout main`, push or
merge. The main session merges and pushes. Before merging or committing in a checkout that others use, check
`git branch --show-current`: another session may have switched it.
