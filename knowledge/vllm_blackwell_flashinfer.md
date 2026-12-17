---
name: vllm_blackwell_flashinfer
description: "`Failed core proc(s): {}` on B200: a vLLM/flashinfer version mismatch; set `VLLM_USE_TRTLLM_ATTENTION=1`"
metadata:
  type: reference
---

**Symptom:** vLLM 0.11 dies at startup on a Blackwell GPU (B200) with only `Engine core initialization failed ... Failed core
proc(s): {}`.

**The empty `{}` says nothing.** The real traceback comes from the `EngineCore` child process, hundreds of lines earlier,
between the progress bars. Search the log for `EngineCore.*Traceback` or `Mismatched number of arguments`. This holds for any
"engine core" failure.

**Cause:** on Blackwell, vLLM picks the FlashInfer attention backend. vLLM 0.11.0 calls it with the arguments of
flashinfer 0.3.1, and a lock file may resolve to 0.5.x, whose function takes more. Older GPUs use another backend and never
reach that code. `enforce_eager` only moves the crash to the first generation.

**Fix:** `VLLM_USE_TRTLLM_ATTENTION=1` avoids the mismatched call. `VLLM_ATTENTION_BACKEND=TRITON_ATTN` is a fallback.
Downgrading flashinfer makes it compile kernels with the node's gcc, which may be too old.

**Also**
- flashinfer compiles kernels into a cache in your home directory. Move it with `FLASHINFER_WORKSPACE_BASE=<scratch dir>`;
  setting `FLASHINFER_CACHE_DIR` does nothing.
- The same version skew breaks some mixture-of-experts models in another code path (an `ImportError` from
  `flashinfer.fused_moe`), where this setting doesn't help. Serve those on an older GPU type or upgrade both packages.
- When flashinfer has to compile at the first request, the server looks healthy until then. It needs `nvcc` and `CUDA_HOME`.
