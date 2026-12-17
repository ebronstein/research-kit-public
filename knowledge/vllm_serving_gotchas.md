---
name: vllm_serving_gotchas
description: "garbage text from compiled graphs, LoRAs that serialize, paths with \"=\", thinking text in answers"
metadata:
  type: reference
---

Seen with vLLM 0.11 unless noted.

- **Read some output before trusting a new model and GPU type.** Some models with a vision tower crashed while capturing CUDA
  graphs, or ran and produced garbage. `--enforce-eager` fixed it. Send one request with a known answer first.
- **An adapter path containing `=`** breaks `--lora-modules name=path` ("too many values to unpack"), because it splits on
  every `=`. The launcher then reports only that the server exited. Use a symlink without `=`. Hydra overrides have the same
  problem: quote the value.
- **Serving several LoRAs is slow with the default `--max-loras 1`:** requests for different adapter names wait for each
  other, even if both names point to the same adapter. Raise it.
- **Reasoning parsers and truncation:** when the thinking is cut off at `max_tokens`, there's no closing tag and the whole
  thinking text can come back as the answer. Handle unfinished thinking, and allow enough tokens.
- **Chat templates that need a user message:** some templates raise "No user query found in messages" for a history with only
  a system message. Insert a short first user message.
- **Chat templates that print today's date** make the same prompt tokenize differently after midnight. Pin the date.
- **A cold start can take more than 10 minutes** on slow shared storage (imports, compilation, graph capture). Raise the
  client's health timeout instead of restarting the server.
- **GPU memory:** "No available memory for the cache blocks" means the weights fit but the KV cache doesn't. Raise
  `--gpu-memory-utilization` slightly, lower `--max-model-len`, or use a larger GPU.
