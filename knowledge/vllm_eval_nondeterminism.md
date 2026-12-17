---
name: vllm_eval_nondeterminism
description: "two greedy runs of the same model differ; compare against a same-input control before believing a difference"
metadata:
  type: reference
---

With `temperature=0`, a fixed seed and the same weights, two vLLM runs still give different text for many prompts. Batch
composition is a large part of it: with one request at a time the runs agree more often, but not always.

- A rerun that gives different numbers is expected. It isn't evidence of a bug or a changed checkpoint.
- Never credit a difference to a change (dtype, code, checkpoint) without a **same-input control**: run the *unchanged*
  setup twice and compare that gap with the one you saw.
- Compare aggregate metrics over many examples, not single outputs.
- If one eval pass contradicts everything else, rerun it before drawing conclusions about the checkpoint.

Seen with vLLM 0.11; newer versions have options for more reproducible kernels, at a cost in speed.
