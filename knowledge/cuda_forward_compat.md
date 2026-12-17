---
name: cuda_forward_compat
description: "run CUDA 13 wheels on an older driver with NVIDIA's cuda-compat package and LD_LIBRARY_PATH, without root"
metadata:
  type: reference
---

PyTorch and vLLM wheels built for a newer CUDA can run on a node with an older driver, without root and without a container,
using NVIDIA's forward-compatibility `libcuda`:

1. Download the `cuda-compat-<version>` `.deb` from NVIDIA's CUDA apt repository for your architecture.
2. Unpack it: `ar x <file>.deb && tar xf data.tar.*`, and copy its `compat/` directory somewhere shared.
3. `export LD_LIBRARY_PATH=<that dir>:$LD_LIBRARY_PATH` in the job. `torch.version.cuda` and the driver check then agree.

Check NVIDIA's compatibility table for the oldest driver each package supports. NVIDIA supports this mainly on
data-center GPUs. It has also worked on RTX workstation cards, but verify outputs there before trusting them.

Forward compat doesn't fix glibc. If a prebuilt wheel needs a newer glibc than the node has (`GLIBC_2.xx not found`), use a
container or build from source.
