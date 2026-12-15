# AV2 luma transform and strip storage

The [strip reader](../codecs/av2/rtl/av2_ac_strips.sv) accepts the same
four-byte planar words as `av2_means`. It emits one record per 16×16 block
in Morton order within each 64×64 superblock. Each record contains the
exact luma sum, rounded Y/U/V means and signed quantized luma AC values.
The integrated configuration retains 35 AC positions. A second setting
with 54 positions is tested only at the transform interface.

## Storage and computation

The on-chip luma array transposes its cell addresses every 64 lines. When
a superblock finishes, two rows of the next stripe can reuse its storage.
The two spare columns allow four rows of overlap before the first release.
A cell stores two 64-pixel rows. Each row occupies fifteen 36-bit words
by placing the first four pixels in the spare high nibbles of the next
eight words. The other words retain all four pixels in the low 32 bits.
Two banks provide the necessary bandwidth for simultaneous capture and
readout. Chroma needs only distributed RAM for sums and means.

The [forward transform](../codecs/av2/rtl/av2_ac_forward.sv) folds pairs
of samples about the block center, adding for even frequencies and
subtracting for odd frequencies. It computes two horizontal frequencies
per cycle and then one coefficient per cycle in diagonal scan order.
No intermediate rounding is needed. Subtracting a spatially constant
predictor would leave every AC coefficient unchanged because the non-DC
kernel rows sum to zero.

The [model](../codecs/av2/model/ac_forward.py) uses two integer matrix
products with the AV2 v1.0.0 16-point DCT kernel. For each AC result `t`,
Q80 uses `min(127, (abs(t) + 200704) // 401408)` with the original sign.
The RTL replaces division by 49 with the multiplier 2675 and a 17-bit
right shift after the scaling and rounding bias. The reciprocal is exact
over the unsaturated range. The predictor applies any further thresholding.

## Simulated

Verilator 5.020 checked all 8,160 blocks and 783,360 accepted words per
padded 1920×1088 I420 frame. The test covers malformed coordinates, reset
during processing, padded rows, both signs of saturation, backpressure,
and stable output under stalls. The scalar and NumPy oracles also matched.

| Input | Positions including DC | AC values checked | Unstalled cycles per block |
|---|---:|---:|---:|
| Synthetic, random seed 477 and directed edges | 36 | 285,600 | 122 |
| Same synthetic frame | 55 | 440,640 | 157 |
| First archived J31 frame from the 500-frame capture | 36 | 285,600 | 122 |

The cycle count is the minimum observed transfer interval after filling
the pipeline with data available and the receiver ready. End-to-end
throughput also depends on the source, prediction, entropy and transport.
The synthetic SHA-256 is
`62bfaf807f088b3bad5eecf8b933110cbce88a1eda344fda2f60ac463261f258`.
The archived frame SHA-256 is
`37c1ace17002457f4f73f3dbe95878640de464d45384ccc3d5d6ab5fdb29fd9f`.
The capture stays local.

Run from the repository root with Python 3.10 or later and Verilator.
NumPy enables the additional vectorized cross-check.

```bash
python3 -B codecs/av2/verify/test_ac_forward.py
python3 -B codecs/av2/verify/test_ac_forward.py --n 55
python3 -B codecs/av2/verify/test_ac_forward.py --frame /path/to/reference.i420
```

## Routed out of context

Vivado 2026.2 build 6713330 targeted `xcsu45p-sbvd529-2-i` with a 5.333 ns
clock, default `N=36`. Resources below cover only the two forward modules.

| Stage | LUT | FF | RAMB36 | DSP | Setup / hold slack (ns) |
|---|---:|---:|---:|---:|---:|
| Synthesized | 1,826 | 1,949 | 30 | 34 | +2.257 / +0.016 |
| Routed out of context | 1,790 | 1,949 | 30 | 34 | +1.532 / +0.006 |

All 5,906 routable nets were routed with zero errors. Vivado warned that
the isolated clock has no `HD.CLK_SRC`, interface pins lack partition
locations and some connectivity checks require the full design. These
figures cover internal paths only. See [integrated results](av2-hardware.md)
for complete builds.

```bash
script="$PWD/codecs/av2/verify/ac_strips.tcl"
build=$(mktemp -d)
(cd "$build" && vivado -mode batch -nojournal -source "$script")
cat "$build/route-hier.rpt"
```

| Source | SHA-256 |
|---|---|
| `av2_ac_strips.sv` | `edc7d0a8b5ecab5ee59a09796b1f9718d5c5a7b6be679a2707fbec3316487816` |
| `av2_ac_forward.sv` | `9e11204d5d2abcec05645d4442e4bfe4d76071e32d3d534a5e021ff4c9f368e9` |
