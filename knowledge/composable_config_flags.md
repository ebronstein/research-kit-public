---
name: composable_config_flags
description: "optional style: separate switches for independent choices, not one coarse boolean"
metadata:
  type: feedback
---

When a filter or option has more than one independent dimension, give each its own flag, so every combination can be expressed.
For example, two flags `allow_short` and `allow_duplicates` instead of one `strict`.

Choose defaults that reproduce the existing behavior, and check that each meaningful combination is reachable. The set of
variants is often the experiment itself.
