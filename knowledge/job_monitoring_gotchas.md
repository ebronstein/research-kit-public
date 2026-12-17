---
name: job_monitoring_gotchas
description: "watchers fail silently: an ssh error looks like \"job gone\"; keep state in files and confirm with sacct"
metadata:
  type: feedback
---

Silence looks the same as "nothing happened", and "the remote command failed" gets read as "the remote command found
nothing". Most monitoring mistakes come from these two.

**For studies that run for days,** keep the state outside the Claude session: a cron job that polls a file of job ids and
appends state changes to an `events.log`, which a session reads when it wakes. A watcher inside a session dies with it.

**Correct polling**
- A job missing from `squeue` is *unknown*, not finished. Only `sacct -X -n -j <id> -o State` settles it.
- `squeue -j <id>` exits 1 once the job has left the queue, so "skip when the exit code isn't 0" goes quiet exactly when the
  job ends. Do the squeue-then-sacct fallback remotely in one ssh call; then empty output means ssh failed.
- `sacct` lags for a job submitted seconds ago. Never conclude "it wasn't submitted" and submit again; check `squeue`.
- `sacct ... | awk` returns awk's exit code, so a database outage looks like "no jobs". Check that the output isn't empty.
- Print a timestamped line for every poll, including failed ones, and stop loudly after several failures in a row.
- A watcher that reports changes must print each job's state in its baseline, not a count.
- Treat every state other than PENDING as a reason to look, including FAILED.
- Also flag a RUNNING job whose log hasn't changed for a long time: it may hang.

**In general**
- Test a poller on a job that has already finished.
- If a cluster is down, probe it rarely (once an hour), from one place.
- `pkill -f` and `pgrep -f` match their own launcher: [[pgrep_pkill_f_self_match]].
- A long command started inside a foreground `ssh host '...'` dies when the call times out. Start it detached
  (`setsid nohup ... > log 2>&1 < /dev/null &`) and check its log.
