#!/bin/bash
# Report whether the Claude memory backup is healthy.
#   exit 0 = healthy, 1 = stale or failing, 2 = never ran
# Local-only and fast (stats one file) unless --remote is passed.
set -uo pipefail
KIT_ENV="${RESEARCH_KIT_CONFIG:-$HOME/.config/research-kit}/env"
# shellcheck disable=SC1090
[ -f "$KIT_ENV" ] && . "$KIT_ENV"
STATE_DIR="$HOME/.local/state/claude-memory-backup"
MAX_AGE_H=${MAX_AGE_H:-36}        # the cron is daily; 36h allows one missed run
QUIET=0; REMOTE=0
for a in "$@"; do case "$a" in
  --quiet) QUIET=1 ;;              # print only when unhealthy (for .bashrc)
  --remote) REMOTE=1 ;;            # also look at the newest archive on the backup host
esac; done
say() { [ "$QUIET" = 1 ] || printf '%s\n' "$*"; }
warn() { printf '%s\n' "$*" >&2; }

if [ -f "$STATE_DIR/last-error" ]; then
  warn "claude-memory-backup: LAST RUN FAILED -- $(cat "$STATE_DIR/last-error")"
  warn "  log: $STATE_DIR/backup.log"
  exit 1
fi
if [ ! -f "$STATE_DIR/last-success" ]; then
  warn "claude-memory-backup: NEVER RAN (no $STATE_DIR/last-success)"; exit 2
fi
LAST=$(cat "$STATE_DIR/last-success")
AGE_H=$(( ( $(date +%s) - $(date -d "$LAST" +%s) ) / 3600 ))
if [ "$AGE_H" -gt "$MAX_AGE_H" ]; then
  warn "claude-memory-backup: STALE -- last success $LAST (${AGE_H}h ago, limit ${MAX_AGE_H}h)"
  warn "  check: crontab -l; tail $STATE_DIR/backup.log"
  exit 1
fi
say "claude-memory-backup: OK -- last success $LAST (${AGE_H}h ago)"

if [ "$REMOTE" = 1 ]; then
  H="${CLAUDE_MEMORY_BACKUP_HOST:-}"; B="${CLAUDE_MEMORY_BACKUP_DIR:-}"
  [ -n "$H" ] && [ -n "$B" ] || { warn "claude-memory-backup: host/dir not set in $KIT_ENV"; exit 1; }
  D="${B%/}/${CLAUDE_MEMORY_BACKUP_NAME:-$(hostname -s)}"
  R=$(ssh -o BatchMode=yes -o ConnectTimeout=20 "$H" "ls -1t '$D'/memory-*.tar.gz 2>/dev/null | head -1" 2>/dev/null)
  [ -n "$R" ] || { warn "claude-memory-backup: no archives found on $H:$D"; exit 1; }
  say "  newest on $H: $(basename "$R")"
fi
