# Reducing AV2 bursts during hand motion

[Live dual notebook](../boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb) · [Test footage and generator](av2-motion-inputs.md) · [Earlier bitrate study](av-bitrate.md) · [SCU200 setup](../boards/scu200/source/camera/imx477/ports/dual/README.md)

Use `motion` for the SCU200 cam8 diagnostic and `motion45` for the
standalone SU45P design. They share the same AV2 encoder. AV1, raw
frame DMA and the paired comparison are confined to the SCU200 image.
The original `dual` and `su45` targets remain available.

## Physical SCU200 Rev B

[Paired hardware results](../boards/scu200/source/camera/imx477/ports/dual/motion/hardware.json) · [Routed image hashes](../boards/scu200/source/camera/imx477/ports/dual/motion/scu200/image.sha256)

The cam8 diagnostic ran on the SCU200 over volatile JTAG with PCIe
Gen3 ×4. The IMX477 at J31 reported 2,333 lines and 12,000 clocks per
line. Both encoders consumed identical 1920 × 1080 frames. Each row
below is a separate paired take on the same loaded image. The table
uses full-run scoring on all frames, including both transitions.

| Physical input | Frames | AV1 Mb/s | AV1 VMAF | AV2 Mb/s | AV2 VMAF | AV2 minimum | AV2 frames >90 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Chart | 500 | 2.778 | 93.441 | 0.828 | 95.550 | 95.135 | 500 |
| Chart to sensor bars and back | 240 | 2.046 | 93.378 | 0.969 | 95.096 | 91.515 | 240 |
| Exposure step and return | 240 | 2.602 | 92.647 | 0.931 | 94.135 | 87.359 | 239 |
| High gain | 90 | 2.196 | 91.300 | 0.802 | 92.244 | 91.880 | 90 |

Each capture ran at 30.004 fps with no missing IDs. The software
models reproduced all 1,070 native packets per codec. AVM and
libdav1d matched every expected visible reconstruction. The exposure
change at index 89 produced the only AV2 score below 90. The next
picture was a key and scored 95.447. Readback confirmed that exposure
and gain returned from 600 and 970 to 2,000 and 928. Color bars were
disabled after the test. The chart's median AV2 times from first
input word to first and last entropy bytes were 0.229 and 15.760 ms.
The host receives the complete paired record at DMA completion.

The live notebook showed all 900 synchronized previews over 30 seconds
with no skipped previews or missing IDs. It scored 456 pairs. The
median score lag was 17 frames, and preview submission followed host
DMA completion by 31.1 ms at the median and 46.0 ms at p95. This
excludes exposure, camera readout and screen presentation. Sampled
AV2 VMAF averaged 95.537 on the live chart. The archived motion
recordings below exercise behavior that the live static chart cannot.

## Three IMX477 hand sweeps

The new profile stayed under 6 Mb/s in every complete 30-picture window
on these recordings. It still sends a large packet for a keyframe. In
the first take the largest AV2 packet remained **72,250 bytes**. The
improvement is in the amount of data sent over a second. Across
1,413 windows, 780 reached 6 Mb/s on the earlier AV2 design and
zero reached it on the revised profile. The aggregate rate dropped
from 5.707 to 4.188 Mb/s, a 26.6% saving. Mean VMAF rose from
95.942 to 96.037. [See the measurements and stream hashes](../boards/scu200/source/camera/imx477/verify/av2-motion.json).

| J31 recording | Encoder | Mean Mb/s | Peak 30 Mb/s | Mean VMAF | Minimum | Frames >90 |
|---|---|---:|---:|---:|---:|---:|
| First | Adaptive AV1 | 5.620 | 7.288 | 96.867 | 92.761 | 500 |
| | Earlier AV2 | 5.770 | 7.974 | 96.421 | 88.559 | 493 |
| | Motion AV2 | **4.231** | **5.697** | **96.503** | 90.543 | 500 |
| Second | Adaptive AV1 | 5.721 | 6.617 | 96.922 | 92.755 | 500 |
| | Earlier AV2 | 6.147 | 7.651 | 95.815 | 88.397 | 492 |
| | Motion AV2 | **4.475** | **5.834** | **95.766** | 90.094 | 500 |
| Third | Adaptive AV1 | 5.031 | 6.535 | 96.027 | 92.776 | 500 |
| | Earlier AV2 | 5.204 | 7.617 | 95.591 | 88.814 | 498 |
| | Motion AV2 | **3.856** | **5.820** | **95.840** | 89.320 | 499 |

![Rolling rates on the first hand sweep](av2-motion.svg)

Each take contains 500 consecutive pictures from the J31 IMX477 and
471 overlapping windows. Each row measures the same padded I420 bytes
as its two peers, beginning at a key. Rates use the native coded packet,
including headers, at nominal 30 fps. A window counts 8 times the sum
of 30 packet lengths divided by one million. IVF, raw pixels and DMA
metadata are excluded. Scores use the complete 1920 × 1080 crop,
stock AVM v1.0.0 or libdav1d, and libvmaf `vmaf_v0.6.1` on every frame.

These are **replays of camera recordings**. The first AV1 row uses
archived adaptive FPGA packets. The other two use the adaptive C encoder
because their original AV1 configuration was untagged. Its first 40
native packets on the first recording matched the archived stream
including the key at index 39. The earlier AV2 baseline uses the Q80
encoder model. A result at a different bitrate and quality cannot
establish an equal-quality advantage over AV1. AV1's mean VMAF was
higher on each hand sweep. The new AV2 profile traded 0.049 VMAF
against the earlier AV2 on the second take.

The first recording selected the 17 and 22 KiB thresholds and chroma
settings. The initial implementation scored below 90 on six frames of
the second take. Preserving more low-motion detail recovered these at
a cost of 0.006 Mb/s. The third recording was held out from tuning.
All three show the same chart in the background. The six-megabit
target is empirical and the 90-point threshold is not a per-frame
guarantee.

### Equal-quality estimate on the first sweep

At 96.503 VMAF, the revised AV2 replay measured **4.231 Mb/s**.
Linear interpolation between the two nearest uniform AV1 controls
estimates **5.268 Mb/s** for the same VMAF, a **19.7%** saving.
This estimate applies to this clip and the uniform-cutoff C sweep.
The adaptive AV1 FPGA run is a separate measured point at higher
quality. The lowest measured AV1 rate exceeds 4.231 Mb/s, so an
equal-rate VMAF estimate would require extrapolation.

| Uniform AV1 AC cutoff | 56 | 64 | 68 | 80 | 96 |
|---|---:|---:|---:|---:|---:|
| Mb/s | 5.610 | 5.300 | 5.194 | 4.972 | 4.467 |
| VMAF | 96.816 | 96.549 | 96.396 | 96.060 | 95.640 |

The interpolation weights the byte counts at cutoffs 68 and 64 by
0.2999 and 0.7001 respectively. All five runs used the same 500
padded inputs, had zero reference overflows and matched the
libdav1d reconstruction. The key intervals can differ. To reproduce,
run the AV1 sweep below on the first camera recording with
<code>--modes ac56 ac64 ac68 ac80 ac96</code> in a new directory.

## RTL verification

The initial key and two inter pictures passed the AVM check. In timed Verilator
replays of all three hand sweeps, every one of 1,500 tiles matched
the model byte for byte. The continuously assembled streams decoded
to exactly the expected visible pixels with AVM. Across 100 key
intervals the latest first and last bytes occurred at cycles 42,475
and 3,020,031 (0.227 and 16.107 ms at 187.5 MHz). Each frame had at
least 6,249,107 cycles. No input stalls or aborted pictures occurred.

The dual cam8 simulation also replayed frames 39–48 of the first
sweep, starting at a shared key. All ten raw pictures and both
sets of packets matched with burst input and one 64-bit output
transfer every six clocks. Peak occupancy was 480 camera words.
The public eight-picture vectors, PCIe tests, output stalls, reset
and camera fault tests passed. A forced overflow discarded the
affected frame and the next key matched a clean start.

## Other inputs and limits

| Input | Frames | Motion AV2 Mb/s | Peak 30 Mb/s | Mean VMAF | Minimum |
|---|---:|---:|---:|---:|---:|
| Static J31 chart | 500 | 0.827 | 1.216 | 95.537 | 95.108 |
| High gain | 90 | 0.801 | 1.082 | 92.148 | 91.754 |
| Scene change | 12 | 4.944 | Too short | 96.158 | 93.301 |
| Generated transit | 96 | 15.884 | 19.125 | 55.738 | 0.000 |

These are model encodes checked against every visible AVM sample.
The artificial high-contrast scene exposes two independent limits.
Every one of its 45 keys exhausts the 32 KiB store. Subsequent
large AC values collapse to signed unit levels, losing texture in
the lower rows. Only 31 of the 96 frames scored above 90. The
first key also fills the standalone 1,024-word camera FIFO at cycle
1,090,313 in the stalled simulation. The encoder aborts it. The
dual image's 32,768-word queue also filled at line 540 on that
input. With backpressure, all 96 planar RTL frames matched the
model and AVM. The reported synthetic rates and quality describe
that coded sequence. Neither timed design sustained this scene
at camera speed.

## What changed on the FPGA

* The key still uses qindex 80. Its 16 × 16 luma blocks retain up to 35
  AC values each, a two-bit map and a bounded 32 KiB exception store.
  The encoder still predicts from the last key at the same spatial
  position with a zero motion vector. Luma mean change detects activity.
* For inter pictures, qindex 128 increases the dequantization step from
  49 to 196. Round the full signed AC difference before reducing it to
  eight bits. The DC path uses the same reciprocal multiplier as the
  key. A second frozen probability context supplies the coefficient
  distributions. The key keeps its original tables.
* A luma mean change of at least three codes retains AC differences of
  magnitude three or greater. Other blocks require four. After an inter
  tile of at least 17 KiB the activity threshold rises to six codes and
  chroma mean differences up to six codes are suppressed instead of
  three. Luma DC suppresses differences up to two codes throughout.
* An inter tile of at least 22 KiB requests a key on the next frame.
  The earlier threshold was 32 KiB. The 30-frame moving and 120-frame
  quiet limits still apply. A key clears the previous rate history.
  Inputs are causal and no full raw reference, external memory,
  re-encoding pass or host rate decisions are required.
* The `CPR8` footer identifies this profile as `0x80380450`. The host
  selects the correct uncompressed header from the key flag and
  profile. It rejects a profile switch within a capture. All prediction,
  quantization, range coding and refresh decisions run in RTL.

## Reproduce the tests

Use the [dual prerequisites](../boards/scu200/source/camera/imx477/ports/dual/README.md#build-and-program)
and an empty output directory. Run from the repository root.

```bash
set -euo pipefail
camera="$PWD/boards/scu200/source/camera/imx477"
av="$PWD/codecs/av2"
mkdir -p "$camera/build"
work=$(mktemp -d "$camera/build/motion.XXXXXXXX")
python3 -B "$av/tools/check_cdfs.py"
python3 -B "$av/verify/sequence.py" "$work/key" --motion
AV2_MOTION=1 AV2_SIMULATOR="$work/sim" bash "$av/verify/stream.sh" \
    "$work/key/three.i420" "$work/rtl" --timed --stalls
python3 -B "$av/verify/sequence.py" "$work/key" --motion \
    --source "$work/key/three.i420" --rtl "$work/rtl"

# Public stress input. Substitute a local camera reference for camera testing.
python3 -B "$camera/verify/motion_inputs.py" "$work/inputs" --sheet
raw="$work/inputs/reference.i420"
python3 -B "$camera/verify/motion_replay.py" "$raw" "$work/model" --scene transit
# Camera input at the IMX477 cadence. The synthetic stress input
# needs the planar path because the standalone input FIFO fills.
AV2_MOTION=1 AV2_SIMULATOR="$work/planar" bash "$av/verify/stream.sh" \
    "$work/key/three.i420" "$work/plane" --stalls
python3 -B "$av/verify/replay_tiles.py" "$work/planar" "$work/model/motion" \
    "$work/planar-stress" --jobs 4
head -c 3133440 "$raw" > "$work/first.i420"
"$work/sim" "$work/first.i420" "$work/overflow" --timed --stalls --expect-overflow 0
python3 -B "$av/verify/test_ac_recovery.py" --simulator "$work/sim"
```

For a camera take set <code>raw</code> to the archived padded file, run
<code>motion_replay.py</code> into a new model directory, and pass that
directory's <code>motion</code> subdirectory to <code>replay_tiles.py</code>
with <code>"$work/sim"</code>, a new output path and <code>--timed</code>.

For a three-way comparison, point `AV1_PROJECT` at the local AV1
camera project supplying the C oracle. Use the same `raw` and `work`
as above. These runs can take several minutes and produce several
gigabytes of local files.

```bash
python3 -B "$camera/verify/motion_replay.py" "$raw" "$work/old" --scene transit --legacy
python3 -B "$camera/verify/av1_sweep.py" "$AV1_PROJECT" "$raw" "$work/av1" --modes combined
python3 -B "$camera/verify/motion_compare.py" --reference "$raw" \
    --legacy "$work/old/l25-d3-b32/stream.ivf" --av1 "$work/av1/combined/output.ivf" \
    --candidate "$work/model/motion" --output "$work/comparison" --scene transit
```

To compare against the archived FPGA AV1 packets for the first take,
use `--baseline` with the [matched AC replay](av2-quality-replay.md)
directory in place of `--reference`, `--legacy`, `--av1` and `--scene`.
The report contains per-picture results, a rolling-rate SVG and a JSON
summary. The full RTL replay checks every tile byte and decodes the
reassembled IVF continuously. Each independent simulation also checks
the autonomous transition into the next key.

## Vivado 2026.2

| Routed target at 187.5 MHz | LUT | FF | BRAM36 | DSP | Setup ns | Hold ns |
|---|---:|---:|---:|---:|---:|---:|
| [SU45P standalone](../boards/scu200/source/camera/imx477/ports/dual/motion/su45/resources.json) | 8,504 | 8,762 | 64 | 50 | +0.740 | +0.011 |
| [SCU200 cam8 dual](../boards/scu200/source/camera/imx477/ports/dual/motion/scu200/resources.json) | 27,028 | 31,210 | 167.5 | 131 | +0.845 | +0.010 |

The standalone camera design leaves 15,496 LUTs, 39,238 FFs, eight
BRAM36 blocks and 46 DSPs on SU45P. Within the SCU200 design, the
AV2 core used 4,295 LUTs, 4,422 FFs, 59 BRAM36 and 50 DSPs.
Both implementations used zero UltraRAM. All [19 shared source
hashes](../boards/scu200/source/camera/imx477/ports/dual/motion/shared.json)
match. The SU45P result is a route only.

Both routes passed bus-skew and timing checks with zero routing
errors, unclocked pins or unconstrained internal endpoints. Vivado
reported 40 CDC-15 and 14 TIMING-18 warnings on SU45P. On SCU200
it reported 182 CDC-15, 15 TIMING-18 and one TIMING-9 warning, as
on the earlier cam8 build. These cover clock-enable crossings,
missing I/O delay constraints and unrecognized crossing logic.
No TIMING-16 warning appeared. The CDC, methodology and DRC reports
contained no critical warnings or errors. Positive slack applies
to the constrained paths. The reports leave board-level I/O and
clock-crossing review open.

```bash
cd "$camera"
bash ports/av2/build.sh motion route | tee "$work/scu.log"
bash ports/av2/build.sh motion45 route | tee "$work/su.log"
stage=$(sed -n 's/^AV2_BUILD_PASS //p' "$work/scu.log")
small=$(sed -n 's/^AV2_BUILD_PASS //p' "$work/su.log")
python3 -B ports/av2/check.py "$small" --paired "$stage"
(cd "$stage" && sha256sum --quiet -c source.sha256 image.sha256)
(cd "$small" && sha256sum --quiet -c source.sha256 image.sha256)
codec="$stage/work/vivado-prores.stream/codec"
# Confirm the known synthetic failure on cam8. This expects a rejected picture.
python3 -B ports/dual/timed/check.py "$stage" --source "$work/inputs/reference.i420" \
    --frames 0 --expect-overflow
```

Follow the [SCU200 startup instructions](../boards/scu200/source/camera/imx477/ports/dual/README.md#build-and-program)
with the new stage and its matching probes. For a finite notebook
and a separate, fully scored capture, run the following sequentially.

```bash
python3 -B verify/dual_notebook.py "$work/live" --frames 300 --profile motion
python3 -B verify/dual_capture.py "$work/paired" --camera "$codec/codec_shell.pdi" \
    --scene chart --frames 500 --buffer
python3 -B verify/av2_check_capture.py "$work/paired"
```
