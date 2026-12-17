---
name: ssh_usekeychain
description: "`UseKeychain` makes Linux ssh abort with exit 255; add `IgnoreUnknown UseKeychain`"
metadata:
  type: reference
---

`UseKeychain` exists only in macOS's ssh. On Linux it isn't a warning: ssh refuses the whole config ("Bad configuration
option") and every `ssh`, `scp` and `rsync` exits 255.

It can work for days and then break, because an existing `ControlMaster` connection is reused without reading the bad
lines. When that connection expires, everything fails at once and it looks as if the cluster went down.

**Fix:** put `IgnoreUnknown UseKeychain` at the top of `~/.ssh/config`.
