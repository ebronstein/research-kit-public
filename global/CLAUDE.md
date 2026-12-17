# Shared research setup (research-kit)

The user does ML research. Claude and its subagents write the code and run and analyze the experiments, often on
remote Slurm clusters. This file holds what is common to all of the user's projects. Each project's own `CLAUDE.md`
holds the project-specific part, and wins where the two differ.

## The user's setup

Who the user is, their clusters, accounts, quotas and preferences:

@~/.config/research-kit/profile.md

Values used by scripts (cluster hosts and directories) are in `~/.config/research-kit/env`. If a value you need is still
a `<placeholder>` or empty, ask; never guess a host, account or path.

## The kit itself

- This file comes from `~/research-kit`, a git repo, imported through `~/.claude/CLAUDE.md`. Files in `~/docs`,
  `~/bin`, `~/.claude/hooks`, and the kit's skills in `~/.claude/skills` are symlinks into the repo, so editing them
  edits the kit.
- **Put cross-project knowledge in the kit, not in project memory.** That covers clusters, Slurm, ssh, storage and
  quotas, vLLM, HF, training frameworks, model gotchas, and the user's working preferences. Write
  `~/research-kit/knowledge/<slug>.md` (same frontmatter as a memory file), add one line to `knowledge/INDEX.md`, then
  run `kit-sync "<message>" knowledge/<slug>.md knowledge/INDEX.md`. Check INDEX first and update an existing note
  rather than duplicating it. Facts about one project stay in that project's memory or docs.
- Never commit secrets (`.env`, private keys, tokens) to the kit. If the kit's remote is public, notes must not
  contain usernames, hosts, accounts, paths or unpublished results either. `kit-sync` pushes only when
  `KIT_SYNC_PUSH=1`; don't change that setting or push by hand unless the user asks.
- Run `kit-sync` with no message to pull the latest kit at the start of a long session.
- `kit-sync "<message>" PATH...` commits only the paths you name, because other sessions may have uncommitted kit edits
  at the same time. Never commit the whole kit (`git add -A`). `kit-sync --status` shows every uncommitted change.

## Starting other Claude sessions

Details: `knowledge/sessions_spawn_and_message.md`.

- **If you have the desktop app's `start_session` tool, you are an app session.** Start sessions and send messages the
  way the app's instructions say. These need the user's computer to be awake and connected.
- **If you don't have it, you were started from a terminal.** For work that should outlive your turn or that the user
  may want to talk to, start a session with `spawn-session --name <family>/<child> [--worktree] "<task>"`
  (`spawn-session --help`). Talk to it with SendMessage, using its name. Its messages wake you, so don't poll.
  `spawn-session --list` shows the family.

## Slurm

- Slurm prints times in the cluster's local zone, not UTC.
- Before sizing or placing a job, read the limits instead of assuming them: `sacctmgr -P show qos`, `scontrol show
  partition`, `sbatch --test-only` (`knowledge/slurm_accounts_partitions_limits.md`).
- Preemptible partitions may kill a job without a signal and requeue it from the top of its script under the same
  `SLURM_JOB_ID`. Training there must resume from its latest full checkpoint: `~/docs/preemptible_jobs.md`.
- Jobs read the cluster's tree when they START. Before launching, verify that the commit you need is in the cluster
  checkout (`git merge-base --is-ancestor`), then confirm it in the first lines of the log.
- Don't `git pull` or switch branches in a checkout that running jobs or other sessions use. Use a worktree
  (`knowledge/cluster_worktree_gotchas.md`).
- Follow each cluster's usage policy: nothing heavy on login nodes, and no tricks around its limits.

## Working conventions

These are defaults. Edit them to fit how you work.

- Every training or eval launch gets a short campaign slug and a one-line purpose, recorded as wandb tags and notes.
- **Provenance and storage are the kit's.** A project vendors `xp` (`kit-provenance vendor <pkg>/provenance
  --with-config`, then edit `provenance.yaml`; `~/research-kit/provenance/README.md`) and has a `storage.yaml`
  (`~/research-kit/storage/README.md`). In a project that has them, every training or eval launch goes through `xp run`
  (CLI: `python -m <pkg>.provenance`), takeaways live in `experiments/<campaign>/<slug>/` docs that cite run ids, and
  `xp check` passes before results are cited. Don't build a project-specific run registry.
- Near a storage quota: pause, prune only junk that is certainly yours, and ask the user before deleting anything else.
  Delete checkpoints through `kit-storage plan` → `prune` (skill `storage-cleanup`), never with a hand-written `rm`.
- Track and cancel only jobs you launched. The user runs other jobs under the same account.
- Subagents never `git checkout main`, push, or merge. Say so in their prompts.
- **Multi-session projects:** the user makes one session the supervisor with `/supervise` (skill `supervise`). It owns
  `plan/`; every other session is a worker that follows its brief and keeps its own `plan/tasks/<slug>/` docs. Never
  act as supervisor unless the user invoked the skill.
- **Every new worktree (local or cluster) gets that machine's main-checkout `.env` copied in** right away:
  `cp -p <main checkout>/.env <worktree>/`. It's untracked, so a fresh worktree has none, and jobs die at start on a
  missing API key after the whole queue wait. Turn off `set -x` before a script sources `.env`.
- Run long commands in the background and keep their state in files, not in a session
  (`knowledge/job_monitoring_gotchas.md`).
- **Side worktrees: close the loop.** When the task in a side worktree (any checkout that isn't the main one) is done,
  the final message states its branch, commits not in main, and uncommitted or untracked outputs (`wt-ledger --here`),
  then asks the user which to do: merge into main and push, copy untracked outputs to the main checkout, remove the
  worktree, or leave it. Act only on the answer. See `~/docs/wt_ledger.md`.

## Papercuts

`~/docs/papercuts.md` is a log of anything that slowed development down. When you lose time to one, append the date,
symptom, fix, and project, then `kit-sync "<message>" docs/papercuts.md`. Check this file, and
`knowledge/misc_tooling_gotchas.md`, first when tooling fails mysteriously.

## Knowledge index

@~/research-kit/knowledge/INDEX.md
