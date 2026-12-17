#!/usr/bin/env bash
# Install research-kit for the current user. Idempotent: safe to re-run after `git pull`.
#
#   ./install.sh --dry-run           # print what would change, change nothing
#   ./install.sh                     # symlinks, config skeletons, CLAUDE.md import, Claude Code hooks
#   ./install.sh --no-hooks          # leave ~/.claude/settings.json alone
#   ./install.sh --with-cron         # also add a daily wt-ledger backup (and the Claude memory backup, if configured)
#   ./install.sh --project ~/myproj  # also seed ~/myproj/CLAUDE.md from the template (if absent),
#                                    # and skip kit skills that ~/myproj/.claude/skills already has
#
# Existing files that differ from the kit's copy are moved to <file>.pre-kit.<timestamp> before being replaced by a
# symlink (skills: to ~/.claude/skills.pre-kit.<timestamp>/), so nothing is lost. ~/.ssh is never touched.
set -euo pipefail

KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONF="${RESEARCH_KIT_CONFIG:-$HOME/.config/research-kit}"
DRY=0; DO_CRON=0; DO_HOOKS=1; PROJECT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --with-cron) DO_CRON=1 ;;
    --no-hooks) DO_HOOKS=0 ;;
    --project) [ $# -ge 2 ] || { echo "--project needs a directory" >&2; exit 2; }; PROJECT="$2"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

TS=$(date +%Y%m%d_%H%M%S)
say() { printf '  %s\n' "$*"; }
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }

# link SRC DST: make DST a symlink to SRC, backing up a differing DST first.
link() {
  local src="$1" dst="$2"
  # same file already: a link to it, or a parent of DST is itself a link into the kit
  if [ -e "$dst" ] && [ "$(readlink -f "$dst")" = "$(readlink -f "$src")" ]; then return; fi
  run mkdir -p "$(dirname "$dst")"
  if [ -e "$dst" ] || [ -L "$dst" ]; then
    if [ -f "$dst" ] && [ ! -L "$dst" ] && cmp -s "$src" "$dst"; then
      run rm "$dst"
    else
      local bak="$dst.pre-kit.$TS"
      # A skill folder renamed in place would still be loaded as a second skill, so move it out of skills/.
      case "$dst" in "$HOME/.claude/skills/"*) bak="$HOME/.claude/skills.pre-kit.$TS/$(basename "$dst")"; run mkdir -p "$(dirname "$bak")" ;; esac
      say "backup: $dst -> $bak"
      run mv "$dst" "$bak"
    fi
  fi
  say "link: $dst -> $src"
  run ln -s "$src" "$dst"
}

if [ ! "$KIT" -ef "$HOME/research-kit" ]; then
  echo "install.sh: the kit is at $KIT, but its imports and docs need it at ~/research-kit." >&2
  echo "  Move it there, or link it: ln -s '$KIT' ~/research-kit" >&2
  exit 1
fi

echo "== docs, bin, hooks, skills"
for f in "$KIT"/docs/*.md; do link "$f" "$HOME/docs/$(basename "$f")"; done
for f in "$KIT"/bin/*; do [ "$(basename "$f")" = __pycache__ ] && continue; link "$f" "$HOME/bin/$(basename "$f")"; done
for f in "$KIT"/hooks/*.py; do link "$f" "$HOME/.claude/hooks/$(basename "$f")"; done
# A project skill with the same name would clash with the user-level one; the project's wins.
for d in "$KIT"/skills/*/; do
  d="${d%/}"; name="$(basename "$d")"
  if [ -n "$PROJECT" ] && [ -d "$PROJECT/.claude/skills/$name" ]; then
    say "skip skill $name: $PROJECT/.claude/skills/$name exists"; continue
  fi
  link "$d" "$HOME/.claude/skills/$name"
done
case ":$PATH:" in *":$HOME/bin:"*) ;; *) say "note: ~/bin is not on your PATH; add it in your shell profile" ;; esac

echo "== your settings ($CONF)"
for p in env:env.example profile.md:profile.example.md; do
  if [ -e "$CONF/${p%%:*}" ]; then
    say "$CONF/${p%%:*} exists; not touching it"
  else
    say "create $CONF/${p%%:*} from config/${p##*:} (FILL THIS IN)"
    run mkdir -p "$CONF"
    run cp "$KIT/config/${p##*:}" "$CONF/${p%%:*}"
  fi
done

echo "== ~/.claude/CLAUDE.md import"
# ~/.claude/CLAUDE.md may be a symlink; edit its target.
CM="$HOME/.claude/CLAUDE.md"
CM_REAL="$(readlink -f "$CM" 2>/dev/null || echo "$CM")"
IMPORT="@~/research-kit/global/CLAUDE.md"
if [ -f "$CM_REAL" ] && grep -qF "$IMPORT" "$CM_REAL"; then
  say "already imported in $CM_REAL"
else
  say "append import to $CM_REAL"
  if [ "$DRY" = 0 ]; then
    mkdir -p "$(dirname "$CM_REAL")"
    printf '\n<!-- research-kit: shared cross-project instructions -->\n%s\n' "$IMPORT" >> "$CM_REAL"
  fi
fi

if [ "$DO_HOOKS" = 1 ]; then
  echo "== ~/.claude/settings.json hooks"
  SETTINGS="$HOME/.claude/settings.json" DRY="$DRY" TS="$TS" python3 - <<'EOF'
import json, os, shutil
path = os.environ["SETTINGS"]
cfg = json.load(open(path)) if os.path.exists(path) else {}
hooks = cfg.setdefault("hooks", {})
wt = "python3 ~/.claude/hooks/wt_guard.py"
wants = [  # (event, matcher, hook): wt-ledger's unsaved-work guard for side worktrees (~/docs/wt_ledger.md)
    ("Stop", None, {"type": "command", "command": wt, "timeout": 20}),
    ("SessionStart", "startup", {"type": "command", "command": wt, "timeout": 20}),
    ("SessionEnd", None, {"type": "command", "command": wt, "timeout": 60}),
]
changed = False
for ev, matcher, want in wants:
    groups = hooks.setdefault(ev, [])
    if any(h.get("command") == want["command"] for m in groups for h in m.get("hooks", [])):
        print(f"  {ev} hook {want['command']} already present")
        continue
    g = {"hooks": [want]}
    if matcher:
        g["matcher"] = matcher
    groups.append(g)
    changed = True
    print(f"  add {ev} hook {want['command']}")
if changed and os.environ["DRY"] == "0":
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        shutil.copy2(path, f"{path}.pre-kit.{os.environ['TS']}")
    text = json.dumps(cfg, indent=2) + "\n"
    with open(path, "w") as f:
        f.write(text)
EOF
fi

add_cron() {  # add_cron MARKER COMMENT LINE
  # not grep -q: it exits at the first match, and under pipefail crontab's SIGPIPE then reads as "absent"
  if crontab -l 2>/dev/null | grep -F "$1" >/dev/null; then say "cron for '$1' already present"; return; fi
  say "add cron: $3"
  [ "$DRY" = 1 ] && return
  { crontab -l 2>/dev/null || true; echo "# $2"; echo "$3"; } | crontab -
}
if [ "$DO_CRON" = 1 ]; then
  echo "== crontab"
  S="$HOME/.local/state/wt-ledger"
  run mkdir -p "$S"
  add_cron 'wt-ledger backup' "wt-ledger: daily worktree report + unsaved-work backup. Docs: ~/docs/wt_ledger.md" \
    "30 2 * * * flock -n $S/cron.lock timeout 1800 sh -c \"$HOME/bin/wt-ledger --all > $S/report.md; $HOME/bin/wt-ledger backup --all\" >> $S/cron.log 2>&1"
  # shellcheck disable=SC1091
  if ( [ -f "$CONF/env" ] && . "$CONF/env"; [ -n "${CLAUDE_MEMORY_BACKUP_HOST:-}" ] && [ -n "${CLAUDE_MEMORY_BACKUP_DIR:-}" ] ); then
    add_cron 'backup-claude-memory.sh' "Back up Claude memory dirs (append-only). Docs: ~/docs/claude_memory_backup.md" \
      "0 3 * * * $HOME/bin/backup-claude-memory.sh >/dev/null 2>&1"
  else
    say "skip memory backup cron: set CLAUDE_MEMORY_BACKUP_HOST and _DIR in $CONF/env, then re-run --with-cron"
  fi
fi

if [ -n "$PROJECT" ]; then
  echo "== project $PROJECT"
  if [ -f "$PROJECT/CLAUDE.md" ]; then
    say "$PROJECT/CLAUDE.md exists; not touching it"
  else
    say "seed $PROJECT/CLAUDE.md from templates/project-CLAUDE.md"
    run mkdir -p "$PROJECT"
    run cp "$KIT/templates/project-CLAUDE.md" "$PROJECT/CLAUDE.md"
  fi
  if [ -z "$(compgen -G "$PROJECT/*/provenance/VENDORED_FROM")$(compgen -G "$PROJECT/src/*/provenance/VENDORED_FROM")" ]; then
    say "TODO: vendor provenance (xp): cd $PROJECT && kit-provenance vendor <pkg>/provenance --with-config"
    say "      then edit provenance.yaml (see $KIT/provenance/README.md)"
  fi
  [ -f "$PROJECT/storage.yaml" ] || say "TODO: write $PROJECT/storage.yaml (see $KIT/storage/README.md)"
fi

echo "== done. Next: fill in $CONF/env and $CONF/profile.md (README, step 3)."
