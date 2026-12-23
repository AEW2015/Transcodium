# Native conditioner with AVX2

`filter-avx2.so` exports the existing `adjust` C ABI. It requires AVX2,
three separate buffers and the same 854×480 I420 layout as the original
flight policy. Input and output each hold 614,880 bytes. The state holds
6,420 bytes in row-major order. Pass the existing strength in 12..16, mode
`ord("m")`, `ord("e")` or `ord("w")`, and a nonzero start flag on the first
frame of a sequence. This version targets that host contract only.

The implementation keeps the exact probe, signed integer rounding and
reflection rules. It updates 16 rolling column sums per vector and applies
the gain in 16-bit lanes. The gain is 5..20 and a 9×9 box sum including
rounding reaches at most 20,695. Compile-time checks exhaust all possible
rounded numerators for the 7×7 and 9×9 means. Two 16-sample vectors pack
into each output store. The final overlapping store stays within its row.

From this directory use `taskset -c 2 bash build.sh` and `bash test.sh`.
The build needs only the existing local Verilator image for its C++
compiler. The test uses the frozen original library, the existing strength
routine, FFmpeg and clips 01 and 02 in the benchmark suite. Both build
and test use core 2. The original filter and its policy files remain intact.

The independent ctypes comparison checks both native 90-frame prefixes
against their recorded input digests. For each mode it also processes
24 synthetic images including extreme luma jumps, saturated edges, border
impulses and noise at each of five strengths. All 900 comparisons matched
the complete I420 picture and state. The test also checked memory guards,
source integrity, reset behavior with independent stale history and UV
pass-through. No media files were saved.

| Mode | Original median ms | AVX2 median ms | AVX2 p95 ms | Median speedup |
| --- | ---: | ---: | ---: | ---: |
| Motion | 1.510 | .197 | .260 | 7.67× |
| Edge | 1.505 | .196 | .259 | 7.66× |
| Wider | 1.259 | .211 | .275 | 5.97× |

Timings use 300 ctypes calls per mode after 30 warm-up calls on 30 actual
flight inputs, alternating library order and measuring just the calls.
`equivalence.json` includes hashes and a separate timing run that also
calls the strength selector. These measurements exclude capture, image
preparation, transport and FPGA latency. No device access was involved.
