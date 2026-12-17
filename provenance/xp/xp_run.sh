# xp_run: `python -m <pkg>.provenance run` for sbatch scripts that run several tracked runs in sequence.
#
# A single run should be exec'd (`exec python -m <pkg>.provenance run ...`); a script can exec only one command. For
# several, source this file and call xp_run with the same arguments as `xp run`:
#
#   source <pkg>/provenance/xp_run.sh
#   xp_run --name a --purpose "..." -- cmd1
#   xp_run --name b --purpose "..." -- cmd2
#
# The runner runs in the background while the batch shell waits. On SIGTERM / SIGINT / SIGHUP (time limit, scancel,
# requeue) the shell forwards the signal, waits for the runner to finalize the manifest, and exits 128+signal, so
# later runs don't start. Returns the runner's exit code otherwise.
#
# The module name comes from where this file sits (the chain of dirs with an __init__.py); set XP_MODULE to override.
_xp_module() {
  local d
  d="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  local mod="${d##*/}"
  d="${d%/*}"
  while [ -f "$d/__init__.py" ]; do mod="${d##*/}.$mod"; d="${d%/*}"; done
  echo "$mod"
}
XP_MODULE="${XP_MODULE:-$(_xp_module)}"

xp_run() {
  XP_SIGNALS_FORWARDED=1 python -m "$XP_MODULE" run "$@" &
  _XP_RUN_PID=$!
  trap '_xp_run_forward TERM' TERM
  trap '_xp_run_forward INT' INT
  trap '_xp_run_forward HUP' HUP
  local rc=0
  wait "$_XP_RUN_PID" || rc=$?
  trap - TERM INT HUP
  return $rc
}

_xp_run_forward() {
  kill -s "$1" "$_XP_RUN_PID" 2>/dev/null
  # `wait` returns early if another signal arrives (slurm signals every process); keep waiting until the runner exits
  while kill -0 "$_XP_RUN_PID" 2>/dev/null; do wait "$_XP_RUN_PID" || true; done
  exit $((128 + $(kill -l "$1")))
}
