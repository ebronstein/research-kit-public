# Claude memory backup

Claude Code keeps each project's memory in `~/.claude/projects/<project>/memory/`. Nothing else has a copy, so one bad
`rm -rf` loses it. `backup-claude-memory.sh` tars every memory directory to another host over ssh, once a day if you
want. It's off until you configure it.

## Set up

1. In `~/.config/research-kit/env`, set `CLAUDE_MEMORY_BACKUP_HOST` (an ssh host that needs no prompt) and
   `CLAUDE_MEMORY_BACKUP_DIR` (an absolute directory there). Memory can hold private notes: pick a place only you read.
2. Run `~/bin/backup-claude-memory.sh` once and look at the log.
3. `~/research-kit/install.sh --with-cron` adds the daily job (03:00 local time; it also adds the wt-ledger one).

| | |
|---|---|
| Log | `~/.local/state/claude-memory-backup/backup.log` |
| Heartbeat | `last-success` and `last-error` next to the log |
| Health check | `~/bin/check-claude-memory-backup.sh` (`--quiet`, `--remote`) |
| Destination | `<host>:<dir>/<this machine's short hostname>/memory-YYYYmmdd-HHMMSS.tar.gz` |

## How it behaves

- **Append-only.** Remote archives are never deleted, unless you set `CLAUDE_MEMORY_BACKUP_KEEP=N` to keep the newest N.
- **Skips unchanged content.** It hashes every memory file and uploads only when something changed.
- **Verified.** It compares checksums after the upload. On any failure it keeps the local archive, records the reason in
  `last-error`, and tries again next time.
- **Never writes into a Claude tree.** It refuses a destination inside a `.claude` directory or one named `memory`.

Cron output goes to `/dev/null`, so the job can't report its own failure. Put the health check in `~/.bashrc`: it's
silent when all is well, and only reads local files.

```bash
~/bin/check-claude-memory-backup.sh --quiet
```

## Restore

Copy an archive back and unpack it somewhere else first. Paths inside are relative to `$HOME`.

```bash
mkdir -p /tmp/restore && tar xzf memory-YYYYmmdd-HHMMSS.tar.gz -C /tmp/restore
```

Look at it, then copy the files you want with `rsync -a` (leave out `--delete`: it would propagate removals).

## The symlink hazard

If `memory` is a symlink, `rm -rf memory` removes the link, but `rm -rf memory/` (trailing slash) can empty the
directory it points to. Don't share one memory directory between config trees with a symlink; copy it.
