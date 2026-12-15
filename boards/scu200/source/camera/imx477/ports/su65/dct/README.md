# Serial AV1 transforms for the SCU200 small design

[apply.py](apply.py) converts the pinned libaom-generated butterfly RTL into
six 64-word instruction tables and installs one `su65_dct` in the staged
`rtl/common/av1_recon_plane.sv`. The parent [overlay](../apply.py) connects
it to the single plane worker and retains its scalar quantizer. The template
[dct.sv](dct.sv) needs the generated tables before simulation or synthesis.

Each stage buffers two vectors in distributed RAM and issues one output
coordinate per clock. Its two multipliers implement rotations, copies and
signed sums. The factors ±8192 implement exact copies and negations in Q13.
Doubling Q12 coefficients permits a single fixed rounding bias of 4096 and
a right shift of 13 for both precisions. Only inverse addition and subtraction
nodes saturate to 16 bits. The ROMs fold in the input or output permutation.

## Stream contract

Use active-high synchronous reset. Set `is16`, `inverse` and `cos12` before
the first sample of a pass and hold through its final output. Forward 16-wide
rows use `cos12=1`. Forward columns and 8-wide transforms use Q13, and inverse
transforms always use Q12. Samples are signed 18-bit values in natural order.
The unit accepts one sample per clock when `in_valid` is high, including
back-to-back vectors. It permits input gaps. Consume every `out_valid` sample.

| Width | First input to first output, continuous | Clocks for a full plane pass |
|---|---:|---:|
| 16 | 120 | 376 |
| 8 | 72 | 136 |

Four passes on Y, U and V consume 2,592 clocks per 16×16 region when
each pass drains before the next. That accounts for 21,150,720 transform
clocks per 1920×1088 frame. Quantization, worker I/O, entropy encoding,
memory stalls and the rest of the pipeline add to this figure.

## Offline verification

From the camera project, with Icarus, Python 3 and Yosys available, run

```sh
python3 -B ports/su65/dct/verify.py "$baseline" --estimate
```

This copies the plane from the indicated staged source to a temporary
directory and checks repeatable staging. [compare.sv](compare.sv) compares
against all four original RTL pipelines across eight width, direction and
precision selections. It checks sample order and cycle timing, reset in
flight, gapless bursts, random gaps, impulses, extremes and randomized
residuals. [The saved run](result.json) passed 16,384 vectors and 196,608
output samples.

The optional Yosys UltraScale+ mapping estimates 787 logic LUTs, 24 RAM32M16,
five SRL16E, 1,279 FFs and 12 DSP48E2 for the isolated transform. Counting
eight LUT sites per RAM32M16 and one per SRL gives around 984 LUT sites.
Use the integrated SCU200 Vivado implementation for final area and timing.
For standalone SCU200 synthesis on a licensed Vivado installation, add
`--export serial.sv` to the verification command and run
`vivado -mode batch -source ports/su65/dct/synth.tcl` in the same directory.
The native Vivado launch here stopped at license check 17-3969.
