---
name: nccl_p2p_off_pcie
description: "on PCIe GPUs with `NCCL_P2P_DISABLE=1`, multi-GPU training can be an order of magnitude slower; larger NCCL buffers help a little"
metadata:
  type: reference
---

On nodes with PCIe GPUs (no NVLink), some sites and setups need `NCCL_P2P_DISABLE=1` because a broadcast otherwise hangs. With
P2P off, GPUs in one node exchange data through shared host memory at about 1 GB/s or less in our tests, an order of
magnitude slower than with P2P. FSDP gathers weights and reduces gradients in every micro-batch, so step time then depends
on the number of micro-batches, not the sequence length.

- `NCCL_BUFFSIZE=33554432` (32 MB) gave up to 1.7 times the throughput for a little host memory. More channels didn't help.
- Before queueing a long multi-GPU run on PCIe nodes, time a few steps and compare with the time limit. Prefer NVLink nodes.
- **Don't simply turn P2P back on.** On some systems it hangs or returns wrong data, for example when the IOMMU translates
  addresses. Test with a program that checks every value, then with a real training run.
