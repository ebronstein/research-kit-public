# research-kit

A cross-project setup for ML research with [Claude Code](https://claude.com/claude-code): shared instructions, Slurm
and training-framework knowledge, helper scripts, hooks and skills. Install it once on the machine where Claude runs,
and every project there starts with the same tools and the lessons earlier projects learned.

It's aimed at LLM training and evaluation on Slurm clusters reached over ssh, with wandb for logging and `uv` for
Python environments. Most pieces work on their own, so take only what you want.

## What is in here

| Path | Installed as | What it is |
|---|---|---|
| `config/` | copied once to `~/.config/research-kit/` | The two files you fill in: `env` (for scripts) and `profile.md` (for Claude) |
| `global/CLAUDE.md` | imported by `~/.claude/CLAUDE.md` | Shared instructions: working conventions, Slurm rules, how to record lessons |
| `knowledge/` | read on demand (index imported) | One-topic notes: Slurm failure modes, job monitoring, quotas, vLLM, LoRA, SkyRL (an RL training framework), wandb, experiment design |
| `docs/` | symlinked into `~/docs/` | Longer guides, and `papercuts.md`, your log of things that cost time |
| `bin/` | symlinked into `~/bin/` | `kit-sync`, `kit-storage`, `kit-provenance`, `wt-ledger`, `spawn-session`, `session-effort`, `md2pdf`, memory backup |
| `hooks/wt_guard.py` | `~/.claude/hooks/` + `settings.json` | Reminds you and Claude about unsaved work in extra git worktrees ([docs](docs/wt_ledger.md)) |
| `skills/` | symlinked into `~/.claude/skills/` | `check-run`, `clean-cluster-tmp`, `rsync-ckpt`, `storage-cleanup`, `research-writing`, `supervise` |
| `storage/` | `~/bin/kit-storage` | Checkpoint registry and reviewed pruning, configured per project ([docs](storage/README.md)) |
| `provenance/` | `~/bin/kit-provenance` | Experiment provenance (`xp run`), copied into each project ([docs](provenance/README.md)) |
| `templates/` | copied when used | Project `CLAUDE.md`, plan docs and worker brief for multi-session projects |
| `ssh/config.example` | not installed | Example ssh host entry |

## 1. Get your own copy

The kit is meant to grow with you: when Claude learns something that applies across projects, it adds a note to
`knowledge/` and commits it. Those notes tend to describe your clusters, so decide first where they go.

- **Private copy (recommended).** A GitHub fork of a public repo is public too. So create an empty private repo, then:

  ```bash
  git clone <url-of-this-repo> ~/research-kit && cd ~/research-kit
  git remote rename origin upstream
  git remote add origin <url-of-your-private-repo>
  git push -u origin main
  ```

  After installing, set `KIT_SYNC_PUSH=1` in `~/.config/research-kit/env` so that `kit-sync` pushes your notes. Get later
  changes from here with `git fetch upstream && git merge upstream/main`.
- **Public fork.** Fork on GitHub, then `git clone <url-of-your-fork> ~/research-kit`. Leave `KIT_SYNC_PUSH=0`: notes are
  committed locally, and you review them before pushing by hand. Good for contributing generic fixes back.

Either way, clone it to `~/research-kit`: the imports and docs use that path.

## 2. Install

You need `git`, `bash`, `python3` (3.10+) and Claude Code, on Linux. The scripts are developed on Linux; on macOS
expect to need GNU coreutils and a newer bash. `kit-storage` and the provenance tool `xp` need `pyyaml`: install it in each
project's venv (`uv pip install pyyaml`), which they use when it's active. `md2pdf` needs `uv` and a
Chromium, and `spawn-session` / `session-effort` need a recent Claude Code (and `tmux` for the latter).

```bash
~/research-kit/install.sh --dry-run
```

```bash
~/research-kit/install.sh
```

The installer symlinks files into `~/bin`, `~/docs` and `~/.claude`, adds one import line to `~/.claude/CLAUDE.md`, and
registers the worktree hook in `~/.claude/settings.json` (skip with `--no-hooks`). An existing file that differs is moved
to `<file>.pre-kit.<timestamp>` first (a skill: to `~/.claude/skills.pre-kit.<timestamp>/`). It never touches `~/.ssh`,
and adds cron jobs only with `--with-cron`.

## 3. Fill in your settings

Both files live in `~/.config/research-kit/`, outside the repo, so they're never committed:

1. **`profile.md`**: what Claude should know about you: your clusters, accounts, partitions, quotas and preferences.
   Claude reads it in every session. Replace every `<placeholder>`.
2. **`env`**: values the scripts need: cluster ssh hosts and directories, whether `kit-sync` may push, and the memory
   backup destination. Nothing has a built-in default: a script that needs an unset value stops and says which.

Then add your ssh hosts to `~/.ssh/config` (`ssh/config.example`) and check `ssh <host> hostname`. Keep API keys in
each project's untracked `.env`, never in the kit.

## 4. Use it in a project

```bash
~/research-kit/install.sh --project ~/my-project
```

This seeds `~/my-project/CLAUDE.md` from the template (if there is none). Then, inside the project:

1. Fill in `CLAUDE.md` with what is specific to the project.
2. `kit-provenance vendor <pkg>/provenance --with-config`, then edit `provenance.yaml`. Every launch then goes through
   `python -m <pkg>.provenance run ...`, which records the commit, config, inputs and outputs.
3. Write a `storage.yaml` so `kit-storage` can list and prune checkpoints.

For a project that spans several Claude sessions, type `/supervise` in one of them: it keeps the plan, splits the work
and reviews what the other sessions produce.

## Keep it up to date

`kit-sync` pulls; `kit-sync "message" PATH...` commits only the named paths, because other sessions may have uncommitted
edits in the kit at the same time. Re-run `install.sh` after a pull that adds docs, scripts or skills.

## Design

- **Two layers.** Shared instructions live at the user level, so every project gets them. Each project's own
  `CLAUDE.md` holds only what is specific to it.
- **Symlinks, not copies.** Installed files point into the repo, so `git pull` updates them and an edit made while
  working is a change you can commit.
- **Knowledge notes, not project memory.** Claude's automatic memory is per project directory, so a cluster lesson
  written there is invisible to the next project.
- **Versions matter.** The notes on vLLM, SkyRL, wandb and Claude Code describe the versions they name. Check yours
  before relying on one, and correct notes that went stale.

## Uninstall

Delete the symlinks that point into `~/research-kit`, the import line in `~/.claude/CLAUDE.md`, the `wt_guard.py`
entries in `~/.claude/settings.json`, and any cron lines. Your old files are the `*.pre-kit.*` ones. To list the links:

```bash
find ~/bin ~/docs ~/.claude/hooks ~/.claude/skills -maxdepth 1 -type l -lname "$HOME/research-kit/*"
```

## Tests

```bash
cd ~/research-kit && uv run --no-project --with pytest --with pyyaml python -m pytest storage/tests provenance/tests
```

## License

MIT, see [LICENSE](LICENSE).
