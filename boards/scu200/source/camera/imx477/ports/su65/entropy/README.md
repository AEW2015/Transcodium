# SU65P single-column entropy overlay

Use `python3 -B ports/su65/entropy/apply.py STAGED_ROOT` once on a private
candidate prepared for paired-fast, BRAM192, one tile, shared DCT, split fabric
and one read credit. The parent SU65P staging script already runs this step.
The overlay changes four files under the staged `rtl/common` directory.
The worker, tile queue, range encoder, byte writer and packetizer are untouched.

## Area tradeoff

The overlay embeds the checked Q80 table from
`fixed-cdfs.hex` in `SCU200_AV1_FIXED_ASSETS`. See the [build instructions](../README.md). The hash check prevents accidental use with different defaults.

- The 200 initialized contexts use 762 words, including adaptation counts.
  A 2,048 × 16 RAM holds defaults in its lower half and mutable contexts
  in its upper half. Each tile starts with a copy. A single update unit
  visits the active entries in order and holds the original bounds for the
  arithmetic writer. No next symbol is accepted until the writer takes
  the result. Reset discards in-flight work and the next tile reseeds.
- The Y, Cb and Cr planes share one generator. It accepts 16×16 and 8×8
  blocks using a common 16-column raster stride. The producer must hold
  each valid row stable until ready. Nonempty rows take one cycle per
  coefficient and empty rows take one cycle. One 256 × 18 RAM supplies
  five neighbor reads in sequence, then supplies signs in forward order.
  All 18 bits are retained, including the most negative level.

These RAM dimensions are RTL requests. Use the integrated Vivado hierarchy
report to determine actual resource savings.

## Local comparison

Run `ports/su65/entropy/check.sh` to stage a fresh baseline and compare
two isolated Icarus simulations. Optionally supply an existing baseline
as the only argument, e.g. `ports/su65/entropy/check.sh "$baseline"`.
The script uses a copy of Icarus specified
by `SCU200_IVERILOG_ROOT`, or tools on PATH. Temporary copies omit the
string type on the CDF filename parameter for Icarus 12 compatibility.

One key and one inter tile each contain a 64×64 superblock with all 16
coding blocks. Inputs include blank rows, isolated DC and final-frequency
coefficients, the negative extreme, dense and sparse values, and row gaps.
The test compares the context address, symbol, maximum symbol, both coder
bounds, and all output bytes. The cases run without a reset between tiles.
They test entropy coding directly, excluding capture, DCT and transport.

Icarus 12.0 returned `SU65_ENTROPY_PASS` with 46,433 matching symbols,
2,898 key bytes and 2,989 inter bytes. The baseline used 203,137 cycles
and the compact design used 313,519 cycles including stimulus and readback.
These are stress-test counts, unsuitable for predicting frame cadence.
Both traces had SHA-256
`fdae4607d57f2c508304df9be18313825396572355f2ecf15513ace16194137b`.
