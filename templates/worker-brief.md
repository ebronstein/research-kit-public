# Task: <slug> — <one-line title>

You are a worker session. The supervisor (`<supervisor session name>`) started you and
owns the project plan in `plan/`. Report to it when you finish, when you're blocked, or
when you find something it needs to know.

## Goal
<What to build or find out, in two or three sentences.>

## Why it matters
<Where this fits in `plan/PLAN.md`, and what depends on it.>

## Scope
- Files and area: <paths>. Don't change <paths other tasks own>.
- Out of scope: <things not to do>.

## Decisions you must respect
<Copy the relevant lines from `plan/DECISIONS.md`. Don't reopen them; if you have
evidence against one, report it.>

## Done means
- <a concrete, checkable outcome>
- Verified by: <command, test, sanity check, or run that shows it works>
- Looked at: <about 20 random raw examples to read: rows of a new dataset, or outputs behind a
  surprising result, a success or a failure. Delete if the task has no data or results.>

## Your docs
<One of:>
- Keep `plan/tasks/<slug>/` (`PLAN.md`, `STATUS.md`, `DECISIONS.md`, from
  `~/research-kit/templates/plan/task/`) up to date on your branch as you go.
- No task docs needed; your final report is enough.

## Rules
- Work and commit only on your own branch, in your worktree. Never `git checkout main`,
  push, or merge; the supervisor merges.
- Take sensible defaults yourself, record them in your `DECISIONS.md` (or your report),
  and carry on. Ask the supervisor only about choices that change the plan or cost a lot.
- Launch every training or eval run through `xp run`. Results that will be cited name
  its run id in the `experiments/<campaign>/<slug>/` docs, and `xp check` passes.

## Report back (short: details go in your task docs)
- Status: done / partial / blocked
- Branch and commits
- What you verified and how, with the result
- Results (with run ids)
- What the raw examples showed, and the best competing explanation for each result
- Anything surprising about the data or setup, even if it doesn't affect your task (for
  example "all training prompts are in English"): it may change how other results are read
- Defaults you took, and open questions
