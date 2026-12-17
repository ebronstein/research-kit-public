---
name: pgrep_pkill_f_self_match
description: "the pattern also matches the shell that launched it; anchor the pattern or use a PID file"
metadata:
  type: reference
---

`pgrep -f` and `pkill -f` search whole command lines, including that of the `bash -c '...'` or ssh command that contains the
pattern. So a loop waiting for a process to end waits for itself forever, and `pkill -f` kills your own shell or ssh session
(exit code 144 in Claude's Bash tool).

- Anchor the pattern to the end of the command: `pgrep -f 'watch\.sh$'`.
- Or write a PID file when starting the process, and use that.
- Or select with a filter that excludes itself: `ps -eo pid,args | awk '/[w]atch\.sh/ {print $1}'`.
- Check that a restarted loop works by a new line in its log, not by counting processes.
