---
name: lora_base_path_across_clusters
description: "\"model does not exist\" after copying an adapter: adapter_config.json holds the other cluster's base path"
metadata:
  type: reference
---

`adapter_config.json` stores `base_model_name_or_path` as it was at training time, often an absolute path. Copy the adapter
to another cluster and vLLM looks for the base model at a path that isn't there. The server never starts, and the client may
only say that the model doesn't exist.

Fix it before evaluating there: set `base_model_name_or_path` to the same base model's local path or its Hub id.

Copy only the adapter directory, not the whole checkpoint: the optimizer and model shards can be ten times larger. The
`rsync-ckpt` skill does that by default.
