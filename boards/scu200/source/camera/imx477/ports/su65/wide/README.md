# Eight-lane Q80 reconstruction worker

Use `--worker wide` with [the SCU200 overlay](../apply.py) to select
[worker.sv](worker.sv). It retains the serial worker’s external handshakes.
Eight copies of [the shared DCT](../dct/) and eight quantizers process
the same coordinate in successive vectors. A 16×16 luma pass issues two
groups of eight vectors. An 8×8 chroma pass issues one.

The transpose RAMs use the XOR of the low three row and column bits to
select banks. Swapping the high row and column bits changes axes. Every
pass completes its last read before receiving the first transform result,
so reads and writes share the same pipelined permutation. The natural-order
RAM first holds scaled residuals, then dequantized coefficients. During the
inverse row pass it receives reordered levels after the DCT has consumed
the corresponding coefficients. A separate pixel RAM supports four-pixel
writes and backpressure. Edge sums advance only on accepted writes.

The [offline check](verify.py) propagates absolute input bounds from
`4 × 255` through each forward-column butterfly, including rounding at each
stage. Maximum post-shift bounds are 3,416 for eight points and 3,997 for
sixteen points. Both fit in signed 16-bit scratch. The inverse row result
and dequantized coefficients use the original signed 16-bit clipping.

## Reproduce

Run from the camera project with Python 3, Icarus and optionally Yosys.

```sh
python3 -B ports/su65/wide/verify.py "$baseline" --estimate
```

The [testbench](compare.sv) drives the serial and wide workers independently.
It checks row addresses, pixel order, coefficients, edge sums, status, stable
stalled outputs, reset in flight and read errors. The [recorded run](result.json)
covered 192 blocks with 29,696 reconstructed pixels and 2,224 coefficient rows.

| Plane | Serial clocks | Wide clocks |
|---|---:|---:|
| 16×16 Y | 2,391 | 787 |
| 8×8 U or V | 847 | 403 |
| Y + U + V | 4,085 | 1,593 |

These counts assume no stalls and one-cycle read responses. The combined
worker takes 61% fewer cycles. Full-frame throughput also depends on entropy
coding, image transport and memory service.

The optional mapping uses the fixed Q80 constants from
`prores_av1_fixed_axi.sv` and Yosys UltraScale+ primitives. The isolated
worker mapped to 8,608 logic LUTs, 240 RAM32M16, 172 SRL16E, 11,930 FFs,
112 DSP48E2 and zero block RAMs. Counting eight LUT sites per RAM32M16
and one per SRL gives about 10,700 LUT sites before packing. The mapping
lists 555 inverters separately. Use the integrated Vivado reports for final
SCU200 area and timing.
