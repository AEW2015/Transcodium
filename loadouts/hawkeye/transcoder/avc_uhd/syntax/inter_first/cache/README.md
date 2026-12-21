# Sony inter reference cache

`avc_uhd_inter_reference_cache.sv` reuses external reference samples within one unweighted 16×16 macroblock. The cache tags samples by plane and coordinate for the active reference handle. Its modulo-indexed windows have 32×32 luma slots and 16×16 slots for each chroma plane. Valid bits clear at each macroblock start. Cold misses forward immediately, cached reads use a registered tag comparison, and an integer plane bypasses caching. [RTL and simulation receipt](sony-inter-reference-cache.json)

The comparison runs the source-native reconstruction bench with the cache bypassed and enabled. All 384 predicted and 384 reconstructed Y, Cb and Cr samples match FFmpeg for each source macroblock in all four runs. The cache retains 9,227 of the fractional B macroblock's 9,728 logical reads. Its 501 external requests cover 357 luma, 72 Cb and 72 Cr coordinates after the reference edge clamp. The P macroblock's integer requests take the same cycles in both configurations. [Sealed original reconstruction](../reconstruct/sony-native-inter-reconstruction.json)

| Source | Configured gap | External requests, bypassed → cached | Prediction cycles, bypassed → cached | Reconstruction cycles, bypassed → cached |
| --- | --- | ---: | ---: | ---: |
| B, AU 1 | 0 | 9,728 → 501 | 19,840 → 19,840 | 20,320 → 20,320 |
| B, AU 1 | 3 | 9,728 → 501 | 48,640 → 22,028 | 49,136 → 22,524 |
| P, AU 3 | 0 | 384 → 384 | 1,152 → 1,152 | 1,632 → 1,632 |
| P, AU 3 | 3 | 384 → 384 | 2,304 → 2,304 | 2,800 → 2,800 |

Cycle counts start when the signed MVD retires. The three-cycle gap schedule exercises request backpressure, one to four cycles of modeled response latency, and stalls on CABAC and output interfaces. The B case reduces external requests by 94.85% under both schedules and reconstruction cycles by 54.16% under the stalled schedule. At the minimum modeled latency, the serial predictor retires a tap in two cycles through either path. These are per-macroblock model cycles. Board clock rate, DDR behavior, utilization and sustained throughput await deployment and measurement.

## Reproduce

Use the private scratch path from a successful [original reconstruction replay](../reconstruct/README.md). Both Verilator builds in this test use one compilation worker.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/cache/test_sony_inter_reference_cache.py \
  "$SCRATCH/cache" "$SCRATCH/inter" --verilator "$VERILATOR"
```

The separate cache control test exercises tag collisions, plane isolation, a different reference handle, same-handle macroblock invalidation, fetch error retry and request and response backpressure.
