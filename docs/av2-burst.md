# Controlling AV2 bitrate on the IMX477

[Live AV1 and AV2 notebook](../boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb) · [Replay metrics](../boards/scu200/source/camera/imx477/ports/dual/burst/replay.json) · [Source recordings](av2-motion-inputs.md) · [Previous motion profile](av2-motion.md)

Build `burst` for **SCU200 Rev B** with simultaneous AV1, AV2 and a raw
verification tap. Build `burst45` for **SU45P** with AV2 alone. Both
use the same J31 input and AV2 source files. The encoder runs without
LPDDR or host rate decisions. The dual diagnostic advertises
`0x80380550` in the CPR8 footer. The host accepts the older profiles
as well and rejects a change of profile within a capture.

## SCU200 measurements

The [cam8 image](../boards/scu200/source/camera/imx477/ports/dual/burst/scu200/image.sha256)
was loaded through volatile JTAG. DONE was high and the PCIe endpoint
returned at 8.0 GT/s ×4 with the `scu200_transcode` driver. The IMX477
at J31 reported ID `0x0477`, 2,333 lines per frame and 12,000 clocks per
line. All four [paired captures](../boards/scu200/source/camera/imx477/ports/dual/burst/hardware.json)
ran at 30.004 fps with zero missing frame IDs. Each encoder consumed
the same image. The packet models matched all 1,070 frames per codec
and stock AVM v1.0.0 and libdav1d matched their visible reconstructions.

| Physical input | Frames | AV1 Mb/s | AV1 VMAF | AV2 Mb/s | AV2 VMAF | AV2 minimum | AV2 frames >90 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Chart | 500 | 2.797 | 93.414 | 0.217 | 95.496 | 94.890 | 500 |
| Chart to sensor bars and back | 240 | 2.065 | 93.394 | 0.359 | 95.347 | 91.738 | 240 |
| Exposure step and return | 240 | 2.543 | 92.389 | 0.376 | 93.846 | 87.137 | 239 |
| Short exposure, high gain | 90 | 2.196 | 91.333 | 0.184 | 92.394 | 91.911 | 90 |

The one AV2 exception was frame index 96 on the exposure step.
The next key scored 95.514. The low-light proxy used 600 exposure
lines and gain code 970 on the same chart. The sensor returned to
2,000 lines and gain code 928, with color bars off.

**Sensitivity to the quality metric.** The AV2 encoder boosts selected
AC coefficients. The standard VMAF metric above ranked AV2 higher on
all four inputs. A second pass with `vmaf_v0.6.1neg`, which limits
credit for enhancement, ranked AV1 higher on all four. For the chart,
bars, exposure step and high gain respectively, the AV1 / AV2 means
were 91.91 / 91.27, 91.85 / 91.58, 90.82 / 90.17 and 89.76 / 89.21.
The same-input comparison of AV2 profiles below is independent of
that ranking because the decoded pictures are identical.

### Comparison against the previous AV2 profile on identical pixels

The previous `motion` software model replayed the exact raw captures
from this run. The `burst` column uses the FPGA stream. All 954
overlapping 30-frame windows used fewer bytes, and decoded visible
frame hashes matched across profiles. The largest individual packet
in each take stayed the same. These mostly stationary inputs benefit
more from grouping skips than the hand-motion recordings below.

| Scene | Motion mean Mb/s | Burst mean Mb/s | Mean reduction | Motion peak Mb/s | Burst peak Mb/s | Largest packet, bytes |
|---|---:|---:|---:|---:|---:|---:|
| Chart | 0.832 | 0.217 | 73.9% | 1.281 | 0.724 | 72,991 |
| Sensor bars | 0.971 | 0.359 | 63.0% | 1.867 | 1.284 | 83,415 |
| Exposure step | 0.985 | 0.376 | 61.9% | 1.960 | 1.398 | 72,945 |
| High gain | 0.802 | 0.184 | 77.0% | 1.086 | 0.482 | 56,029 |

Waiting for all 16 blocks of a superblock costs some startup latency.
On the chart the median time from first camera word to first entropy
byte rose from 0.229 to 0.969 ms relative to the previous image.
The median last byte remained at 15.760 ms. The diagnostic DMA
delivers the complete paired record.

In a separate 900-frame live notebook run the host decoded both
streams at 30.004 fps, with zero missing IDs and one skipped preview.
Of 456 scored pairs, 444 completed during streaming. Sampled AV1 and
AV2 means were 93.428 and 95.487 VMAF. The median score lag was
16 frames. DMA completion to preview submission measured 17.1 ms at
the median and 22.9 ms at p95. This excludes sensor exposure, readout
and browser presentation. The table above uses every frame in each
saved capture.

## Vivado 2026.2 implementation

Both designs met timing at 187.5 MHz with zero routing errors. The
[SCU200 report](../boards/scu200/source/camera/imx477/ports/dual/burst/scu200/resources.json)
includes PCIe, both encoders and raw capture. The
[SU45P report](../boards/scu200/source/camera/imx477/ports/dual/burst/su45/resources.json)
covers the standalone camera design. Only SCU200 was tested on hardware.

| Routed design | LUTs | FFs | BRAM36 | DSPs | Setup slack ns | Hold slack ns |
|---|---:|---:|---:|---:|---:|---:|
| SCU200 dual | 27,439 | 31,591 | 167.5 | 131 | +0.869 | +0.010 |
| AV2 core within SCU200 | 4,698 | 4,805 | 59 | 50 | — | — |
| SU45P standalone | 8,930 | 9,146 | 64 of 72 | 50 | +1.231 | +0.011 |

Neither uses UltraRAM. The standalone design costs 426 additional
LUTs compared with the previous motion version, with unchanged RAM and
DSP counts. All [21 shared files](../boards/scu200/source/camera/imx477/ports/dual/burst/shared.json)
matched by SHA-256. The concurrent SCU200 job was interrupted after
synthesis. Implementation restarted from its saved synthesis checkpoint
with the same staged inputs and settings.

The timing checks found no unclocked registers or unconstrained internal
endpoints. CDC and I/O constraint review remains open. In SCU200 and
SU45P order, Vivado flagged 182 and 40 CDC-15 warnings, 15 and 14
TIMING-18 warnings and one TIMING-9 warning on SCU200.

## Motion replay

Open the [offline comparison notebook](../boards/scu200/source/camera/imx477/camera-av2-burst-review.ipynb)
to plot any of the eight camera takes. The included
[frame data](../boards/scu200/source/camera/imx477/ports/dual/burst/frames.csv)
contains native packet sizes and per-frame VMAF scores, without camera pixels.

Three IMX477 hand sweeps were used to choose the rate thresholds.
Over these 1,500 pictures the average AV2 rate decreased **7.0%** and
the maximum 30-picture rate decreased **2.8%**. The larger change is
how often the rate stayed high. Of 1,413 overlapping windows, 12
exceeded 5.5 Mb/s, down from 48. Mean VMAF decreased by 0.015 points.
The largest packet remained 72,250 bytes. An initial keyframe has no
prior rate history, and transport can still see individual bursts.

| Recording | Profile | Mean Mb/s | Peak 30 Mb/s | Mean VMAF | Minimum | Frames >90 |
|---|---|---:|---:|---:|---:|---:|
| First | Motion | 4.231 | 5.697 | 96.503 | 90.543 | 500/500 |
| | Burst | **3.925** | **5.455** | 96.481 | 90.543 | 500/500 |
| Second | Motion | 4.475 | 5.834 | 95.766 | 90.094 | 500/500 |
| | Burst | **4.212** | **5.668** | 95.762 | 90.094 | 500/500 |
| Third | Motion | 3.856 | 5.820 | 95.840 | 89.320 | 499/500 |
| | Burst | **3.541** | **5.668** | 95.823 | 90.187 | 500/500 |
| Independent | Motion | 3.804 | 5.977 | 95.756 | 89.423 | 298/300 |
| | Burst | **3.487** | **5.783** | 95.724 | 89.423 | 298/300 |

The fourth take, `20261215-084854-035112`, was checked after choosing
the settings. Its 300 raw and visible frame hashes have no overlap with
the other takes. Both profiles scored below 90 at indices 220 and 222.
Across the complete independent take the new profile reduced the mean
by 8.3% and the peak by 3.2%. Over the previously identified active
interval 87–182 the burst rate averaged 5.198 Mb/s with a mean VMAF
of 97.034. A clip-wide target of 4.5 Mb/s does not imply a limit in
every motion interval.

![Prior and new AV2 rates, packet sizes and VMAF on the independent 300-frame take](av2-burst.svg)

The rates include native coded headers and exclude IVF, DMA framing,
raw reference data and transport. A peak sums 30 consecutive native
packet lengths in bytes, including the first key, and multiplies by
0.000008. No window crosses takes. The plots use nominal 30 fps.
Scores use stock AVM v1.0.0 and libvmaf `vmaf_v0.6.1` on every visible
1920 × 1080 frame from each 1920 × 1088 I420 stream. These numbers
describe replay of archived camera inputs.

On the three tuning takes, adaptive AV1 averaged 5.458 Mb/s at
96.605 VMAF. Burst AV2 averaged 3.893 Mb/s at 96.022 VMAF. These
are different quality operating points. The AV1 comparison uses
archived adaptive FPGA bytes on the first take and the adaptive C
model on the second and third, as in the [prior study](av2-motion.md).

For an equal-quality estimate, the first sweep has a
[uniform-cutoff AV1 C sweep](av2-motion.md#equal-quality-estimate-on-the-first-sweep)
on the same raw and visible frame hashes. At 96.481 VMAF, linear
interpolation between cutoffs 64 and 68 with weights 0.5536 and
0.4464 gives 5.253 Mb/s for AV1. The new AV2 replay measured
3.925 Mb/s, **25.3% lower**. This estimate is specific to one
recording and the uniform AV1 controls. The adaptive AV1 hardware
run used a different quality setting.

## FPGA changes

* **Skip empty regions.** Two banks of sixteen 313-bit level records
  allow one 64 × 64 superblock to be tested while another is coded.
  If every quantized luma and chroma level is zero on an inter picture,
  the encoder emits one unsplit skip. It retains the 16 × 16 syntax
  elsewhere. Partition and skip contexts use the actual neighboring
  leaves. The prediction remains a zero-motion copy of the last key.
  An entirely skipped picture fell from 2,749 to 145 native bytes.
* **Refresh without waiting for a frame buffer.** The previous motion
  policy uses 17 KiB and 22 KiB thresholds for pressure and refresh.
  Each merged region earns five bytes of estimated savings for these
  decisions and the quiet test. This estimate keeps shorter skip
  syntax from delaying needed refreshes. It adds no bytes to the stream.
* **Budget and key detail.** The FPGA sums the most recent 29 successful
  tile sizes, excluding headers and the five-byte estimate. At 600 KiB
  or above it keeps magnitude-one keyframe luma AC coefficients only in
  the first 12 scan positions instead of 25. At 688 KiB or above it
  applies the existing tighter inter thresholds. The budget survives
  a normal key and clears on reset or an aborted picture. It is a soft
  budget. Q80 key and Q128 inter headers are unchanged.
* **Quality after small frames.** If a key tile was under 48 KiB and
  its first inter tile under 8 KiB, the second inter picture can use
  a smaller luma deadzone when pressure is low. It retains DC changes
  above one code and AC differences above one in the first two scan
  positions or above two elsewhere. This applied to four of the 1,500
  tuning pictures. Seven keys used reduced detail. The 688 KiB trigger
  was exercised separately with public synthetic data.

## Verification and limits

The first camera-derived RTL proof produced native packet sizes of
72,250, 155 and 145 bytes for a key followed by two inter pictures.
The stock decoder matched the model on all visible samples. The cam8
transport regression checked both codecs on eight public pictures.
The budget and queue tests covered threshold crossings, 29-picture
eviction, stalls and partial banks. A separate forced abort occurred
while the encoder was sending a reduced-detail key. The following
key and inter tiles matched a clean restart, and AVM decoded all
13 accepted pictures across the gap.

On all 1,800 recorded camera pictures, the timed Verilator runs
matched the expected tiles and stock AVM matched every visible sample.
The rolling history was continuous within each take. The tests applied
output stalls and shortened idle blanking after retirement. There were
zero input stalls or aborts. FIFO occupancy peaked at one word. The
latest first and last output cycles were 181,251 and 3,017,240
(0.967 and 16.092 ms), against a minimum period of 6,249,107 cycles.

The [synthetic stress input](av2-motion-inputs.md) still exceeds the
design's limits. All 45 keys requested more than 32,768 bytes for
large AC levels. Under backpressure all 96 planar RTL pictures matched
the model and AVM, but mean VMAF was only 55.706, mean bitrate was
15.377 Mb/s and the peak was 18.685 Mb/s. At camera cadence the
standalone 1,024-word queue overflowed on the first picture at cycle
1,111,743. The dual 32,768-word queue filled at line 564. The timed
tests correctly rejected this input. The planar result cannot be
used as a real-time performance measurement.

## Reproduction

Use the [dual build prerequisites](../boards/scu200/source/camera/imx477/ports/dual/README.md#build-and-program),
including the pinned AV1 assets, Vivado 2026.2, Icarus, Verilator,
NumPy, AVM v1.0.0 and libvmaf. Start from the repository root.

```bash
set -euo pipefail
camera="$PWD/boards/scu200/source/camera/imx477"
av="$PWD/codecs/av2"
mkdir -p "$camera/build"
work=$(mktemp -d "$camera/build/burst.XXXXXXXX")
python3 -B "$av/verify/test_burst_units.py"
python3 -B "$av/verify/sequence.py" "$work/key" --burst
AV2_BURST=1 AV2_SIMULATOR="$work/sim" bash "$av/verify/stream.sh" \
    "$work/key/three.i420" "$work/rtl" --timed --stalls
python3 -B "$av/verify/sequence.py" "$work/key" --burst \
    --source "$work/key/three.i420" --rtl "$work/rtl"
python3 -B "$av/verify/test_burst_recovery.py" --simulator "$work/sim"
python3 -B "$av/verify/test_ac_recovery.py" --simulator "$work/sim"
```

Set `raw` to the path of a local IMX477 recording before running
the next block, for example `raw="$work/chart/reference.i420"` after
capturing the chart below. Supply the padded planar
reference as described in [motion inputs](av2-motion-inputs.md).
The burst simulation must preserve the rolling history across keys.
The long replays shorten only the idle period following a completed
picture. They preserve the line timestamps at the next frame start and
run at least 64 more clocks after retirement. Omit `--skip-idle` to
simulate every blanking cycle. The simulator's separate `--burst`
option accelerates input words and is unrelated to profile selection.

```bash
python3 -B "$camera/verify/motion_replay.py" "$raw" "$work/model" --scene motion --burst
"$work/sim" "$raw" "$work/timed" --timed --stalls --skip-idle
python3 -B "$av/verify/replay_tiles.py" "$work/sim" "$work/model/burst" \
    "$work/timed" --timed --existing
python3 -B "$camera/verify/burst_compare.py" --model "$work/model" --output "$work/replay"
```

Build the two targets into fresh staged directories and check their
source hashes. The earlier `motion` and `motion45` targets remain available.

```bash
cd "$camera"
bash ports/av2/build.sh burst45 route | tee "$work/su.log"
bash ports/av2/build.sh burst route | tee "$work/scu.log"
small=$(sed -n 's/^AV2_BUILD_PASS //p' "$work/su.log")
stage=$(sed -n 's/^AV2_BUILD_PASS //p' "$work/scu.log")
python3 -B ports/av2/check.py "$small" --paired "$stage"
(cd "$small" && sha256sum --quiet -c source.sha256 image.sha256)
(cd "$stage" && sha256sum --quiet -c source.sha256 image.sha256)
codec="$stage/work/vivado-prores.stream/codec"
```

Follow the [SCU200 startup procedure](../boards/scu200/source/camera/imx477/ports/av2/README.md#scu200-startup)
with the dual image and its matching probes. Check startup30 and run
one client at a time. The live preview samples VMAF asynchronously.
The separate finite capture scores every frame.

```bash
python3 -B verify/dual_notebook.py "$work/live" --frames 300 --profile burst
python3 -B verify/dual_capture.py "$work/chart" --camera "$codec/codec_shell.pdi" \
    --scene chart --frames 500 --profile burst --buffer
python3 -B verify/av2_check_capture.py "$work/chart"
python3 -B verify/dual_report.py "$work/chart-report.json" "$work/chart" --neg
python3 -B verify/burst_compare.py "$work/chart" --output "$work/comparison"
```

The two comparisons write `$work/replay/model/results.json` and
`$work/comparison/chart/results.json`, each with a neighboring
`frames.csv` for plotting. Keep the original capture directories
intact for identity checks.
