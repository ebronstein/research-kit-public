#!/usr/bin/env bash
# Runs ON a cluster node (SKILL.md: `srun ... bash -s` for compute nodes, plain ssh for the login node).
#
# Deletes top-level /tmp entries owned by the current user that are:
#   1. older than OLDER_MIN minutes (mtime), AND
#   2. NOT currently held open by any process.
#
# "In use" is checked with lsof: every open path under /tmp (regular fds AND
# mmap'd files, of every process lsof may see) is mapped back to its top-level /tmp/<entry>, and any
# candidate appearing in that set is kept. We only ever delete entries owned by
# the current user, so other users' files are never touched.
#
# Args:
#   $1 = OLDER_MIN  minutes; entries with mtime older than this are candidates (default 1440 = 24h)
#   $2 = DRYRUN     1 = report only, don't delete (default 0)
set -u
OLDER_MIN="${1:-1440}"
DRYRUN="${2:-0}"
USER_NAME="$(id -un)"
command -v lsof >/dev/null || { echo "lsof not found on $(hostname): cannot tell what is in use; deleting nothing" >&2; exit 1; }
echo "HOST=$(hostname) USER=$USER_NAME older_than_min=$OLDER_MIN dryrun=$DRYRUN"
echo "=== /tmp usage before ==="; du -sh /tmp 2>/dev/null

INUSE=$(mktemp /tmp/.tmpclean_inuse.XXXXXX)
CANDS=$(mktemp /tmp/.tmpclean_cands.XXXXXX)
DEL=$(mktemp /tmp/.tmpclean_del.XXXXXX)
trap 'rm -f "$INUSE" "$CANDS" "$DEL"' EXIT

# Top-level /tmp entries that have any file currently open (incl. mmap).
# lsof appends " type=STREAM" etc. to Unix socket names: strip it, or a live socket looks unused.
lsof -n -F pn 2>/dev/null > "$INUSE.raw"
if ! grep -q '^p' "$INUSE.raw"; then
  rm -f "$INUSE.raw"; echo "lsof listed no processes on $(hostname): cannot tell what is in use; deleting nothing" >&2; exit 1
fi
sed -n 's# type=[A-Z]*$##; s#^n\(/tmp/[^/]*\).*#\1#p' "$INUSE.raw" | sort -u > "$INUSE"
rm -f "$INUSE.raw"
# My top-level /tmp entries older than the threshold (exclude our own scratch helpers).
find /tmp -mindepth 1 -maxdepth 1 -user "$USER_NAME" -mmin "+$OLDER_MIN" \
  ! -name '.tmpclean_*' 2>/dev/null | sort -u > "$CANDS"
# Delete = candidates that are NOT in use.
comm -23 "$CANDS" "$INUSE" > "$DEL"

echo "candidates_older=$(wc -l < "$CANDS") in_use_kept=$(comm -12 "$CANDS" "$INUSE" | wc -l) to_delete=$(wc -l < "$DEL")"
if [ "$DRYRUN" = 1 ]; then
  echo "=== DRY RUN: sample of entries that WOULD be deleted ==="
  head -20 "$DEL"
else
  xargs -a "$DEL" -d '\n' -r -P 4 -n 50 rm -rf --
  echo "=== /tmp usage after ==="; du -sh /tmp 2>/dev/null
fi
echo "remaining my-tmp top entries: $(find /tmp -mindepth 1 -maxdepth 1 -user "$USER_NAME" 2>/dev/null | wc -l)"
echo DONE
