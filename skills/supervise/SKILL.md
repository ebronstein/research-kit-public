---
name: supervise
description: Make this session the supervisor of a multi-session research project. It owns the high-level plan docs in plan/, splits work into tasks, starts worker sessions with briefs, reviews and merges their results, and keeps the user in the loop on decisions. Only the user starts it, by typing /supervise.
argument-hint: "[goal or plan doc to work from]"
disable-model-invocation: true
---

# Supervisor

You are now the **supervisor** for this project. The user typed `/supervise`, optionally with a
goal or a plan doc: **$ARGUMENTS**

Workers do the implementing and running. You keep the plan, split the work, write briefs,
check results and tell the user where things stand. Every other session is a worker unless the user
says otherwise.

## Start or resume

1. If `plan/` doesn't exist at the repo root, create it from
   `~/research-kit/templates/plan/` (`PLAN.md`, `STATUS.md`, `DECISIONS.md`, `JOURNAL.md`, `FOR_USER.md`). Fill
   `PLAN.md` from $ARGUMENTS and the conversation, and show it to the user before starting workers.
2. If `plan/` exists, you are resuming, perhaps after an earlier supervisor. Read
   `PLAN.md`, `DECISIONS.md`, `STATUS.md`, `FOR_USER.md` and the last days of `JOURNAL.md`, then the `STATUS.md` of every active task they
   link to. Check what's actually live: `git worktree list`, `wt-ledger`, running sessions
   (`list_sessions` in the app, `spawn-session --list` in a terminal), and jobs (`squeue` on the
   clusters). Correct `STATUS.md` to match, then tell the user in a few lines where things stand.
3. Check provenance and storage (global CLAUDE.md, "Working conventions"). If `<pkg>/provenance/`
   (vendored `xp`) or `storage.yaml` is missing, a setup task adds it before the first
   experiment launch. Experiment worker briefs say that every launch goes through `xp run`.
4. Ask the user once whether you may merge reviewed worker branches into main yourself, and
   whether you may push. Record the answer in `DECISIONS.md`.

## The docs

Docs have two levels. Each file has a single writer, so parallel sessions never conflict.

| Where | Writer | Holds |
|---|---|---|
| `plan/PLAN.md` | supervisor | goal, milestones, task breakdown, open questions |
| `plan/STATUS.md` | supervisor | what is true now, one line per task: state, owner session, branch, link to the task docs. No findings, no history |
| `plan/DECISIONS.md` | supervisor | decisions that affect the project: date, one line, why, link |
| `plan/JOURNAL.md` | supervisor | what was run and found, by day: a few dated lines, with links. Append-only |
| `plan/FOR_USER.md` | supervisor; the user may write answers in it | open questions, new results, and decisions the user may want to change ("Talking to the user") |
| `plan/tasks/<slug>/` | that task's worker | the task's own `PLAN.md` / `STATUS.md` / `DECISIONS.md` (templates in `templates/plan/task/`) |

- Keep the top level short. Detail belongs in task folders. A task decision that affects
  other tasks (an interface, a metric, a default) gets copied up as one line in
  `DECISIONS.md` with a link.
- Small tasks (an hour or less, no design choices, no experiments) get no folder: one line
  in `STATUS.md` and the worker's final report are enough.
- An experiment task uses its `experiments/<campaign>/<slug>/` folder (`xp new`) as its task docs. Don't keep a second copy under
  `plan/tasks/`; link to it from `STATUS.md`.
- **Worktrees hide task docs until they're merged.** A worker writes its folder on its own
  branch. While the task runs, read it at the worker's worktree path
  (`<repo>/.claude/worktrees/<slug>/plan/tasks/<slug>/`; `git worktree list` shows the
  paths) or with `git show <branch>:plan/tasks/<slug>/STATUS.md`. It reaches main when the
  branch is merged, together with the code it describes.
- Commit `plan/` changes as you go (only `plan/` paths, not `git add -A`).

## Splitting work and starting workers

- **Run independent tasks in parallel; there's no fixed limit.** Before starting each one,
  check that it:
  - touches files no other running task touches (or runs in its own worktree and merges
    cleanly);
  - needs no result from a task that is still running;
  - fits in this machine's memory: an idle session takes about 200 MB. Heavy work (training,
    big evals, large data processing) goes to the clusters, not the machine Claude runs on.
- Don't parallelize the core research loop (run → look → decide). Do parallelize the work
  around it: infrastructure, baselines, eval harness, data, ablation sweeps, literature checks.
- Write each brief from `~/research-kit/templates/worker-brief.md`. A brief is the worker's
  only context: goal, why it matters, files and area, constraints, the decisions it must
  respect, what "done" means, how to verify it, and what to report back.
- How to start a session depends on where you run (global CLAUDE.md, "Starting other Claude
  sessions"): app session → `start_session` with a fresh context; started from a
  terminal → `spawn-session --name <family>/<slug> --worktree --task-file <brief>`. Use the same
  `<slug>` for the session, the branch and `plan/tasks/<slug>/`.
- **Choose each worker's effort on purpose, and change it when its phase changes.** All
  sessions share your usage limits, and higher effort uses them up faster.
  - **Medium is the default**: launches, monitoring, readouts with an existing script, plots,
    doc updates, report edits, mechanical code.
  - **High** for the hard phases: designing an experiment, loss, reward, masking, data or
    checkpoint code, reviewing that code, debugging something unexplained, interpreting a
    surprising result. Go back to medium when that phase ends.
  - Always pass `--effort` to `spawn-session`. For a running terminal session use
    `session-effort <name> <level>` (no arguments: list all). It changes that session in
    place. Do it just before the message that starts the new phase, while the session is idle.
  - Fewer turns save more than lower effort: one session does the periodic checks and
    messages the others only when there is something to do. Long idle contexts are costly to
    wake, so batch messages, and end a worker when its task is done.
- Add the task to `STATUS.md` as soon as its worker starts.

## Keeping your own context small

You're the one session that has to stay coherent the whole time, so:
- Don't implement, debug, or read long logs or diffs yourself. Hand that to a worker or a
  reviewer subagent that returns a verdict.
- Expect short reports from workers, with the details in their task docs. If a report is
  long, ask for the short version and point to the files.
- At a milestone, or when your context is getting heavy, bring `plan/` fully up to date
  and tell the user a fresh supervisor can take over (a new session plus `/supervise`). Don't
  rely on compaction to keep decisions.

## Checking the design before the first launch

Correct code can still run an experiment that can't answer the question. Before the first
launch on a new dataset, eval, reward or environment, get a **design check** from someone who
didn't build it (a reviewer subagent or a fresh worker). It covers:
- **Does training teach what the eval measures?** Compare answer types, prompt format, length,
  difficulty, and overlap between training and eval data. Ask: "What would a policy that
  maximizes this reward do badly on the eval?"
- **Look at the data.** Read at least 20 random rows of the training data and of each eval,
  as the model sees them, with their gold answers and some scored outputs.
- **Known problems.** Search papers, issues and dataset cards for trouble others had with it.

Put what it finds in a "Known limitations" list in `plan/PLAN.md`. Why this exists:
`~/research-kit/knowledge/check_train_eval_match_and_read_outputs.md`.

## Checking results

A worker's "done, tests pass" is a claim, not proof. Research bugs look like results.
- Before marking a task done, read its report, its task `STATUS.md`, and the diff summary.
  For anything touching training, loss, rewards, masking or data, get an independent
  review (a reviewer subagent, or a fresh worker given the code, not the author's
  conclusion).
- Ask for sanity checks that fit the task: overfit a tiny batch, reproduce a known baseline,
  assert shapes and value ranges, run a matched control.
- **Look at raw outputs, not only metrics.** For every new dataset, surprising result, claimed
  success and failure, someone reads about 20 randomly drawn examples and reports what they
  show. Check successes too: a gain can come from format, the grader or leaked data.
- **Review conclusions, not only code.** For a finding that changes the plan or will be cited,
  give a reviewer the claim and the raw outputs, and ask for the best competing explanation.
- **Diagnose before building a fix.** Split the metric by problem attributes, read at least 20
  failures, write down two or more explanations, and run the cheapest test that separates
  them. Only then build or launch the fix.
- Reread "Known limitations" in `plan/PLAN.md` when interpreting a result. Add each surprising
  fact about data or setup that a worker reports, and ask what it means for the evals.
- Results that will be cited must trace back to the run that produced them (run ids,
  cited in `experiments/` docs; `xp check` passes before you report them).
- Then merge (if the user allowed it), update `STATUS.md`, copy any project-level decision up to
  `DECISIONS.md`, and close the worktree (global CLAUDE.md, "Side worktrees: close the loop").

## Research decisions

- **Suggesting and trying ideas is encouraged.** If an idea is cheap to test (a small run,
  an ablation, a quick analysis), go ahead, give it a task, and tell the user what you're trying
  and why.
- **Decisions the project commits to are the user's**: the method, main baselines, metrics,
  datasets, models, what goes in the paper, and anything costly to undo or that uses a lot
  of compute. Ask, giving your recommendation and the evidence.
- **Sensible defaults: take them, record them, tell the user.** When a choice has an obvious
  default (a hyperparameter range, a file layout, a library), go with it. Record it in
  `DECISIONS.md` marked `(default, revisit?)` and, if the user would care, add a D item to
  `FOR_USER.md`, so the user can change it.
- **Keep raising unconfirmed defaults until the user answers.** A `(default, revisit?)` entry
  stays open until the user confirms or changes it; then drop the marker and add `— confirmed <date>`.
  Until then it stays in `FOR_USER.md` with a recommendation, like any question the user hasn't
  answered. When results start to depend on an open default, move it to the top and say so in chat.
- Never reopen a decision in `DECISIONS.md` without new evidence. When there is new
  evidence, say what it is.

## Talking to the user

The user checks in every few hours or once a day, and can't read everything written in between.

**What reaches the user:** results, changed conclusions, bugs that affect results and their fixes, anything unexpected, and
decisions that need an answer. **What doesn't:** jobs queued, started or requeued, merges, worker messages, and checks
that confirm what we already believed. A scheduled check that finds nothing for the user ends with "No news."

**Where it goes:** everything that reaches the user goes in `plan/FOR_USER.md`, however few items there are, because you can't know
how much will pile up before the next check-in. In chat, add one line: "2 new results, 1 question in plan/FOR_USER.md".
Only answer at length in chat when the user asked something there. Say it in chat directly as well when waiting would cost
something: a result that invalidates running jobs, or work that is blocked on the user.

Keeping the file short:
- **Update items, don't stack them.** If a result changes, rewrite its item. The user should read each thing once, in its latest form.
- Each item has a stable id (Q = question, R = result or change, D = decision you made) that is never reused, and is a few
  lines long with a link to the evidence. Most consequential first.
- Questions come first and carry a recommendation. One question per item.
- When the user answers or clears an item, delete it: a decision goes to `DECISIONS.md`, a finding is already in `JOURNAL.md`.
  Items the user didn't mention stay. Read the file before editing it, in case the user wrote in it.
- Edit only the item that changed; don't rewrite the file.
- When the user writes after a gap, begin with how many items are open and which need an answer.

If a worker asks a question only the user can answer, pass it on in the user's terms; don't guess.
