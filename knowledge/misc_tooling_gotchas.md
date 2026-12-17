---
name: misc_tooling_gotchas
description: "shell, git, Slurm, Python and LaTeX traps that each cost someone an hour"
metadata:
  type: reference
---

**Shell**
- `ssh` inside `while read ...; do ...; done < file` eats the rest of the file, so only the first line is processed. Use
  `ssh -n`.
- `cmd | tail` returns tail's exit code and hides a failure or an out-of-memory kill. Check `${PIPESTATUS[0]}` or use
  `set -o pipefail`.
- `grep -q` in a pipeline under `pipefail` can fail *because* it found a match: it exits early and the writer gets SIGPIPE.
  Use `grep ... >/dev/null`.
- Wait for an exact final marker in a log, not a loose pattern ("error" matches "mirrored errors: 0"). Before starting the next
  step, check the files themselves.
- `xargs` with empty input still runs the command once. Use `xargs -r`.

**Slurm**
- `sbatch --export=ALL,VAR="a,b"` splits at the comma inside the value. Set the variable in the shell and pass `--export=ALL`.
- `sbatch --wrap` runs `/bin/sh`, where `source` doesn't exist.
- Sites may set common names such as `CLUSTER` in every job. Prefix your own variables with the project's name.
- Two jobs starting in the same second can share a timestamped output directory. Put the job id in the name.

**Git**
- `git worktree add` doesn't copy untracked files such as `.env`.
- `data/` in `.gitignore` doesn't match a *symlink* called `data`. Use `/data`.
- Anything that writes into the checkout during a run (wandb's default directory, for example) makes the tree dirty and trips
  clean-tree checks.
- After a failed cherry-pick, `git cherry-pick --quit` clears the leftover state.

**Python environments**
- `uv pip sync` removes everything that isn't in the requirements, including extras you added later.
- A wheel built for a newer glibc fails at import (`GLIBC_2.xx not found`). Build on the older system or use a container.
- `torchrun -m pkg.wrapper -- train.py` drops the bare `--`. Make such separators optional.
- A progress bar that redraws with `\r` may not reach a log that is copied line by line, so a healthy job looks stuck at 0%.
  Check GPU use before killing it.

**Memory**
- On a small machine, run test suites one at a time, and put a limit on risky commands: `(ulimit -v 4000000; timeout 60 <cmd>)`.
  Symbolic math libraries can use all memory on a single odd input such as a tower of powers.
- Long scripts should write results as they go. One killed after hours with everything in memory leaves nothing.

**Secrets**
- `set -x` before `source .env` prints your keys into the job log. Turn tracing off first, and don't dump the environment.

**LaTeX (TinyTeX)**
- `latexmk` keeps reporting a missing `.sty` after you installed it. Run `latexmk -g`, or `latexmk -C` first.
- Find the package for a missing file with `tlmgr search --global --file /<name>.sty`.
