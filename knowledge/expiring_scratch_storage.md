---
name: expiring_scratch_storage
description: "files on purged or TTL storage: what expires when, hidden caps, and links that dangle"
metadata:
  type: reference
---

Many clusters have large storage where files are deleted after some weeks. It's a good place for checkpoints that may not
be needed, reached through symlinks at their permanent paths (`kit-storage demote`, `promote`, `ttl`).

- **Find out what the cleanup looks at.** It may be access time, change time or creation time, and it may be per file.
  Plan on the strictest. Copy what you need to permanent space (`kit-storage promote`) well before it expires.
- Expiry per file means a run's early checkpoints disappear before its last one.
- **There can be a per-user cap that `df` and `quota` don't show.** Writes fail with "Disk quota exceeded" or an I/O error
  while `df` reports plenty free. Check with `du -s`.
- **Hidden dependencies.** A LoRA in safe storage still can't be served if its merged base model expired. Look at
  `base_model_name_or_path` in `adapter_config.json`. The same goes for a Hugging Face cache whose `blobs` directory is a
  symlink to expiring storage: after the purge, loading fails on a missing path. Delete the dangling link and download again.
- Containers bind only the paths you list, so a symlink into another file system dangles inside the container. Bind that
  path too.
- Before a bulk copy into permanent space, check its quota. A tool that writes "to the run's path" follows symlinks into
  the expiring storage only if you created them first.
