---
name: slurm_times_are_cluster_local
description: "sacct and squeue print the cluster's local time, not UTC"
metadata:
  type: reference
---

`sacct` and `squeue` print Start and End in the cluster's own time zone. Copying them into a log that uses UTC makes ETAs
and "which finished first" wrong by hours, and two clusters may be in different zones.

Use `TZ=UTC sacct ...`, or `SLURM_TIME_FORMAT=%s` for epoch seconds, or write the offset down. Elapsed times are safe.
