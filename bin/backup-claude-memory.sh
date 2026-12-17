#!/bin/bash
# Back up this machine's Claude memory directories to another host over ssh, append-only.
#
# Settings come from ~/.config/research-kit/env (CLAUDE_MEMORY_BACKUP_HOST and _DIR are required; there are no
# defaults). Writes ONLY to the backup directory there. See ~/docs/claude_memory_backup.md
set -uo pipefail

KIT_ENV="${RESEARCH_KIT_CONFIG:-$HOME/.config/research-kit}/env"
# shellcheck disable=SC1090
[ -f "$KIT_ENV" ] && . "$KIT_ENV"

STATE_DIR="$HOME/.local/state/claude-memory-backup"
LOG="$STATE_DIR/backup.log"
KEEP_LAST="${CLAUDE_MEMORY_BACKUP_KEEP:-0}"   # 0 = never delete remote backups; N = keep the newest N archives

mkdir -p "$STATE_DIR"
log() { printf '%s %s\n' "$(date -Is)" "$*" >> "$LOG"; }
# Heartbeat: mark that the job RAN SUCCESSFULLY (an unchanged/skipped run counts).
beat_ok()   { date -Is > "$STATE_DIR/last-success"; rm -f "$STATE_DIR/last-error"; }
beat_fail() { printf '%s %s\n' "$(date -Is)" "$*" > "$STATE_DIR/last-error"; }
fail() { log "ERROR: $*"; beat_fail "$*"; echo "backup-claude-memory: $*" >&2; exit 1; }

SSH_HOST="${CLAUDE_MEMORY_BACKUP_HOST:-}"
BASE_DIR="${CLAUDE_MEMORY_BACKUP_DIR:-}"
[ -n "$SSH_HOST" ] && [ -n "$BASE_DIR" ] || fail "set CLAUDE_MEMORY_BACKUP_HOST and CLAUDE_MEMORY_BACKUP_DIR in $KIT_ENV"
DEST_DIR="${BASE_DIR%/}/${CLAUDE_MEMORY_BACKUP_NAME:-$(hostname -s)}"

# Guard: refuse to ever target a real Claude config tree.
case "$DEST_DIR" in
  */.claude/*|*/.claude|*/memory) fail "backup dir $DEST_DIR looks like a live Claude dir; refusing" ;;
esac

# Collect memory dirs from every configured Claude config dir.
ROOTS=(); for c in ${CLAUDE_MEMORY_CONFIG_DIRS:-$HOME/.claude}; do ROOTS+=("$c/projects"); done
mapfile -t DIRS < <(find "${ROOTS[@]}" -maxdepth 2 -name memory -type d 2>/dev/null | sort)
if [ "${#DIRS[@]}" -eq 0 ]; then log "no memory dirs found; nothing to do"; beat_ok; exit 0; fi

# Skip if nothing changed since the last successful backup.
HASH=$(for d in "${DIRS[@]}"; do echo "$d"; (cd "$d" && find . -type f -exec md5sum {} + 2>/dev/null | sort); done | md5sum | cut -d' ' -f1)
if [ -f "$STATE_DIR/last-hash" ] && [ "$HASH" = "$(cat "$STATE_DIR/last-hash")" ]; then
  log "unchanged ($HASH); skipping"; beat_ok; exit 0
fi

STAMP=$(date +%Y%m%d-%H%M%S)
ARCHIVE="$STATE_DIR/memory-$STAMP.tar.gz"
# Store paths relative to $HOME so the archive is self-describing on restore.
REL=(); for d in "${DIRS[@]}"; do REL+=("${d#"$HOME"/}"); done
if ! tar czf "$ARCHIVE" -C "$HOME" "${REL[@]}" 2>>"$LOG"; then
  rm -f "$ARCHIVE"; fail "tar failed"
fi

if ! ssh -o BatchMode=yes -o ConnectTimeout=30 "$SSH_HOST" "mkdir -p '$DEST_DIR'" 2>>"$LOG"; then
  fail "cannot reach $SSH_HOST or mkdir failed; archive kept at $ARCHIVE"
fi
if ! scp -q -o BatchMode=yes -o ConnectTimeout=30 "$ARCHIVE" "$SSH_HOST:$DEST_DIR/" 2>>"$LOG"; then
  fail "scp failed; archive kept at $ARCHIVE"
fi

# Verify the remote copy before trusting it.
LOCAL_SUM=$(md5sum "$ARCHIVE" | cut -d' ' -f1)
REMOTE_SUM=$(ssh -o BatchMode=yes "$SSH_HOST" "md5sum '$DEST_DIR/$(basename "$ARCHIVE")' 2>/dev/null | cut -d' ' -f1")
if [ "$LOCAL_SUM" != "$REMOTE_SUM" ]; then
  fail "checksum mismatch (local=$LOCAL_SUM remote=$REMOTE_SUM)"
fi

echo "$HASH" > "$STATE_DIR/last-hash"
beat_ok
COUNT=$(tar tzf "$ARCHIVE" | grep -c '\.md$')
log "OK $(basename "$ARCHIVE") ${COUNT} .md files $(du -h "$ARCHIVE" | cut -f1) -> $SSH_HOST:$DEST_DIR"
rm -f "$ARCHIVE"   # remote copy verified; don't accumulate locally

if [ "$KEEP_LAST" -gt 0 ]; then
  ssh -o BatchMode=yes "$SSH_HOST" \
    "cd '$DEST_DIR' && ls -1t memory-*.tar.gz 2>/dev/null | tail -n +$((KEEP_LAST+1)) | xargs -r rm -f" 2>>"$LOG" \
    && log "pruned to newest $KEEP_LAST"
fi
