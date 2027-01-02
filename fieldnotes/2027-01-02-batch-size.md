---
title: Batch size does not change what the baselines or onnxruntime networks answer
author: "@MathysRennela"
date: 2027-01-02
kind: note
related_tasks:
  - qldpc-memory.48-4-7
  - qldpc-memory.90-4-9
  - surface-memory.49-1-7
---

# Batch size does not change what the baselines or onnxruntime networks answer

An official run decodes a random tenth of the shots again, in one smaller call, and every answer must be the same. [Issue
#396](https://github.com/unitaryfoundation/decoder-challenge/issues/396) says that a network with ordinary float32 weights will fail this, because its
sums round differently in another batch. It proposes to pass all shots in small calls of a fixed size. I tested both claims.

- **Networks in `onnxruntime` are not affected.** Four kinds of network gave the same bits in every batch I tried.
- **Plain NumPy is affected, and fixed calls do not help.** About 30% of the outputs still changed in the last digits.
- **The baselines do not care.** Eight of them never changed a prediction.

So I would not add fixed calls. The advice in the example network stands: run float sums in `onnxruntime`. These are local
measurements, not an official result.

## Networks

The networks have 120 inputs, as many as the detectors of a distance-5 surface code. One is trained on 2 million shots of that code: plain layers of 256 and 128
units, which gets 93.8% of 40,000 shots right. The convolution, attention and recurrent (GRU) networks have random weights. That is enough to see rounding, but not to
decode. All weights are ordinary float32 numbers.

I compared the raw outputs bit by bit with those of a single call on all shots, 40,000 for the trained network and 10,000 for the others.

| Network | Random tenth again, as in an official run | Calls of 1 to 1,024 shots | Fixed calls of 64 or 256, other neighbors | Fixed calls, rows shuffled |
| --- | ---: | ---: | ---: | ---: |
| plain layers, `onnxruntime` | 0 | 0 | 0 | 0 |
| convolution, `onnxruntime` | 0 | 0 | 0 | 0 |
| attention, `onnxruntime` | 0 | 0 | 0 | 0 |
| recurrent, `onnxruntime` | 0 | 0 | 0 | 0 |
| plain layers, NumPy `@` | 24 to 26% | 23 to 86% | 28 to 34% | 27 to 32% |

The figures are the share of shots whose output changed. In NumPy the change was about 0.00001 at most, and no answer changed. For this network I estimate one
changed answer in about 19,000 runs that decode 12,000 shots again. That is rare, but it would fail the entry.

Decoding one shot per call cost the trained network about four times the time, 37 µs a shot instead of 9. The convolution and attention networks hardly slowed down.

## Baselines

Each decoder got the same shots in one call, and in calls of 256, 64, 32 and 1. The CPU times are from a busy machine, so small differences mean nothing.

| Task | Decoder | Shots | Predictions changed | CPU time, one call | CPU time, one shot per call |
| --- | --- | ---: | ---: | ---: | ---: |
| `surface-memory.49-1-7` | `pymatching` | 4,096 | 0 | 0.04 s | 0.09 s |
| | `pymatching_correlated` | 4,096 | 0 | 0.13 s | 0.28 s |
| | `ebp_pymatching` | 4,096 | 0 | 77 s | 74 s |
| | `beliefmatching` | 4,096 | 0 | 114 s | 122 s |
| `qldpc-memory.48-4-7` | `bplsd` | 512 | 0 | 340 s | 423 s |
| | `relay_nconv5` | 512 | 0 | 526 s | 756 s |
| | `relaybp` | 512 | 0 | 2,564 s | 2,479 s |
| | `vibelsd` | 512 | 0, two sizes only | 1,123 s | not run |
| `qldpc-memory.90-4-9` | `bplsd` | 128 | 0 | 364 s | 381 s |
| | `relay_nconv5` | 128 | 0 | 3,104 s | 3,888 s |

All of them decode shot by shot inside, so this is what one should expect.

## Limits

- **One processor.** It has AVX2 but not AVX-512. `onnxruntime` uses other code with AVX-512, and some of GitHub's machines have it.
- **Small networks, float32 only.** I did not test 8-bit or 16-bit networks.
- **The `[[48,4,7]]` job was stopped early**, so `vibelsd` ran only in one call and in calls of 256.

## How it was run

- **Networks:** in the worker image pinned in [`suite/suite.json`](../suite/suite.json), with one CPU and no network access. Each ran in two separate containers, which gave
  the same bits. They were built with [`examples/onnxruntime/onnx_graph.py`](../examples/onnxruntime/onnx_graph.py).
- **Baselines:** at commit [c5f3775](https://github.com/unitaryfoundation/decoder-challenge/commit/c5f3775), outside the image. The scripts are not in the repository.
