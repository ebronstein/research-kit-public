---
name: vllm_ignore_patterns_original
description: "vLLM's default ignore pattern misses `original/<file>`, so some models download twice; pass `--ignore-patterns 'original/*'`"
metadata:
  type: reference
---

vLLM ignores `original/**/*` by default when it downloads a model (seen in 0.11 and 0.19). `huggingface_hub` matches with
`fnmatch`, where that pattern needs a second `/`, so files directly in `original/` are *not* ignored. A model repo with a
second copy of its weights there (`openai/gpt-oss-120b`, for example) downloads about twice the data, again and again if you
delete it.

**Fix:** `vllm serve <model> --ignore-patterns 'original/*'`.
