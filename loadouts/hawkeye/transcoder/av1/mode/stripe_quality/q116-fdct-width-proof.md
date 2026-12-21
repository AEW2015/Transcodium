# q116 forward DCT multiplier widths

The proof applies to 16×16 and 32×32 forward DCT_DCT blocks entering through the 8-bit pixel-minus-predictor wrapper. The residual range is −255 through 255. In both pinned implementations the first-pass columns are shifted left by two bits for both sizes. The 16-point columns use COS13 and the 32-point columns use COS12. Column writeback adds its positive rounding bias before shifting right by two or four bits, respectively. Both second-pass rows use COS12.

| Size and pass | Input interval | All multiplier data | ROTATE multiplier data | ROTATE weights |
| --- | ---: | ---: | ---: | ---: |
| 16 columns | ±1,020 | ±15,989 | ±11,360 | ±8,153 |
| 16 rows | ±3,997 | ±62,634 | ±44,509 | ±4,076 |
| 32 columns | ±1,020 | ±37,933 | ±27,116 | ±4,091 |
| 32 rows | ±2,371 | ±88,167 | ±63,025 | ±4,091 |

The proof follows every scheduled butterfly. It checks that the signed 20-bit writebacks, column bias and shifts, and signed 36-bit product sums and rotation rounding cannot wrap. The largest all-operation product sum is bounded by ±580,857,856, which fits signed 31 bits. The all-operation coefficient range is −8,153 through 8,192 because non-rotation stages still select cosine placeholders. Signed 18-bit data and signed 15-bit cosine ports therefore preserve both products at every stage. Actual rotations alone fit signed 17-bit data and signed 14-bit cosine ports. [Canonical interval proof](p1-q116-fdct-width-proof.json)

One Arria 10 variable-precision DSP block supports the sum of two signed 18×19 multiplications. The optional variant fits those operand limits. A physical packing, utilization or timing result requires a fitter run. [Arria 10 Core Fabric and General Purpose I/Os Handbook](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook)

The isolated source generator opts in only through the pixel residual wrapper. The generic line and square core keep full-range signed arithmetic by default. The optional path retains the 20-bit linear arithmetic, 15-bit cosine ports, 36-bit sum, pipeline stages and weighting of the sealed forward cut.

The generic and narrowed line tests each match 71,680 tagged lanes at size 16 and 184,320 at size 32, with output backpressure. The pixel wrapper matches 66,560 and 266,240 libaom coefficients across 260 blocks per size. Peak no-stall cycles remain 464 and 1,312, respectively. [Verilator receipt](p1-q116-fdct-width-rtl-result.json)

The paired 18×15 successor also matched the wide forward profile on the four hard mixer pictures. The canonical replay records the exact enabled pixel wrapper, transform core and line source hashes. AV1 packets, both stock decoder hashes and every release-cycle count matched the wide profile. The slowest picture took 3,884,878 cycles, leaving 21,372 cycles of margin at 32 Hz. [Canonical mixer receipt](p1-q116-fdct-18x15-mixer-result.json)

```sh
python3 prove_q116_fdct_width.py "$NARROW_MODEL_PROJECT" "$FORWARD_MODEL_PROJECT"
nice -n 15 python3 test_q116_fdct_width.py "$NARROW_MODEL_PROJECT" "$FORWARD_MODEL_PROJECT" \
  "$FORWARD_LEAF_RECEIPT" "$FDCT_WIDTH_OUTPUT" --verilator "$VERILATOR" --libaom "$LIBAOM"
python3 stage_q116_fdct_18x15.py stage "$NARROW_PAIRED" "$FORWARD_PAIRED" "$FDCT_WIDTH_PAIRED"
nice -n 15 python3 stage_q116_fdct_18x15.py mixer "$FDCT_WIDTH_PAIRED" "$MIXER_NV12" \
  "$MIXER_AV1" "$FDCT_WIDTH_MIXER" --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```
