---
name: sessions_spawn_and_message
description: "which sessions keep working when your laptop sleeps, and how they start and message each other"
metadata:
  type: reference
---

Tested with Claude Code 2.1.x in late 2026, with Claude running on a remote Linux machine. These features change quickly, so
check `claude --help`.

**Two kinds of session**
- **App sessions** are started from the Claude desktop app. When they run on a remote machine, a running turn continues while
  your laptop sleeps, but starting sessions and passing messages between them goes through the app and waits until the laptop
  is back.
- **Terminal sessions** are started on the machine itself: `claude --remote-control <name>` in tmux, or `claude --bg`. They
  message each other locally and don't need the laptop. With `--remote-control` they also show up in the Claude app.

For long work spread over several sessions, start the parent in a terminal on the machine that stays on.

**Starting children:** `spawn-session --name <family>/<child> [--worktree] "<task>"` (in the kit's `bin/`) starts a background
session, and `spawn-session --list` shows the family.

**Messages**
- SendMessage to an idle session by name starts a new turn in it, so there's no need to poll.
- A message between sessions in different permission modes waits for the user's approval. Start children in the parent's mode.
- `claude agents --json` lists sessions with their pid, name and status. `claude attach`, `logs` and `stop` take a session id.

**Good to know**
- `claude --bg` refuses a directory you never trusted. Run it from the project checkout or one of its worktrees.
- A background session that sits idle for about 8 hours is retired. Wake it with its context from its own directory:
  `claude --bg --resume <session-id> -n <name> --remote-control <name> "<message>"`. It comes back under a new id.
- `session-effort <name> <level>` (in `bin/`) changes a running session's effort. Typing `/effort <level>` in a session also
  changes the default for new ones.
- An idle session uses roughly 200 MB of memory. If the machine runs out, the kernel may kill all of tmux with it.
