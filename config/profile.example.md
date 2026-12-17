# Your setup

<!-- install.sh copies this file to ~/.config/research-kit/profile.md (outside the repo). Claude reads it in every
session. Replace the <placeholders> and delete what doesn't apply. No secrets. -->

- **Who you are:** <name>, <what you work on, in one line>.
- **Where Claude runs:** <your laptop / a small always-on VM / a login node>. <RAM and disk limits worth knowing.>
- **Kit remote:** <private copy: Claude may push notes with kit-sync / public fork: commit locally only>.

## Clusters

<!-- One entry per cluster. Put host names and paths for the scripts in ~/.config/research-kit/env. -->

1. `<alpha>`: `ssh <alpha>`, username `<username>`.
   - GPUs: <types, GPUs per node, node or partition names>
   - Slurm: <account (-A), partitions, QOS, wall-time and per-user GPU limits>
   - Storage: <home / scratch / archive paths, quotas in bytes and in files, what expires, what is backed up>
   - Quirks: <glibc or driver version, no internet on compute nodes, where `uv` lives, ...>

## Preferences

<!-- Examples. Keep the ones you agree with. -->

- GPU budget: <ask before using more than N GPU-hours / cluster time is free, just prioritize>.
- Paid compute and paid APIs: <always ask first>.
- Research updates: <how long, how often, where>.
