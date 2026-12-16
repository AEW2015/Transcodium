# Lowering AV2 keyframe peaks on the SCU200

[Live comparison](../boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb) · [Offline plots](../boards/scu200/source/camera/imx477/camera-av2-burst-review.ipynb) · [Previous burst encoder](av2-burst.md)

Select `detail` for simultaneous AV1 and AV2 on SCU200 Rev B, or
`detail45` for the standalone SU45P camera design. The cam8 profile
word is `0x80380650`. Both use the same FPGA encoder with Q80 keys,
Q128 inter pictures and on-chip references. The host wraps a completed
tile with codec headers and handles display and scoring. Only SCU200
captures raw pixels for diagnostics. The notebook reports individual
packets in decimal kB and encoded rates in decimal Mb/s.

## Live SCU200 results

**To try it**, open the live notebook with the **Python (SCU200 Camera)**
kernel. Restart that kernel if the notebook was open during the update.
Run the single code cell and check for **AV2 detail** in the header.
After a second of stillness, move a hand across the camera and watch
**MAX** for the biggest packet and **30F PEAK** for a full second of
traffic. Interrupt the kernel to finish and see the summary. Each
new run starts with fresh counters.

The SCU200 Rev B loaded the [dual image](../boards/scu200/source/camera/imx477/ports/dual/detail/scu200/image.sha256)
over volatile JTAG. PDI SHA-256 was
`1615fe3e60ccb401748b13b70b3498499ddec4e7ce8cd17478d08f645c6ba21d`.
PCIe returned at 8 GT/s ×4 on `0000:07:00.0` (`10ee:d004`).
J31 reported sensor ID `0x0477`, 2,333 lines per frame and
12,000 clocks per line. The first AV2 key and two inter pictures
were 64,956, 145 and 145 native bytes. Both codecs decoded all three.

### Live preview

On the final 900-frame notebook run, the host decoded both streams
at 30.004 sensor fps with zero missing IDs and 900 preview submissions.
Median DMA completion to Jupyter submission was **17.41 ms** and p95
was **23.72 ms**. The maximum was 117.31 ms. This interval excludes
exposure, FPGA processing, browser buffering and display. An earlier
900-frame run skipped one preview and lost no camera frames.

The scorer kept 456 pairs, 444 of them during capture. Median score
lag was 16 frames and p95 was 22. The stationary live run averaged
2.708 Mb/s and 93.34 sampled VMAF for AV1, 0.174 Mb/s and 95.17
sampled VMAF for AV2. The traces and byte counters use every packet.

On the separate 500-frame chart capture, median first camera word
to first entropy byte for AV2 was **0.229 ms on keys**, 0.969 ms
on inters. Empty regions have to wait for the skip decision. Median
time to last byte was 15.760 ms overall. The AV1 medians across all
pictures were 0.457 and 15.903 ms. Both packets were ready on the
host a median 2.330 ms after paired DMA completion.

### Paired raw comparison

The [bench measurements](../boards/scu200/source/camera/imx477/ports/dual/detail/hardware.json)
and [frame trace](../boards/scu200/source/camera/imx477/ports/dual/detail/hardware.csv)
cover 1,070 additional frames, each captured once and encoded by both
FPGA cores. Each run reached 30.004 fps with zero missing IDs. Every
native packet matched its model and every visible reconstruction
matched stock AVM v1.0.0 or libdav1d. The offline scores use every
1920 × 1080 frame. Rates include headers and startup at nominal 30 fps.

| J31 scene | Frames | AV1 Mb/s | AV1 VMAF mean / min | AV2 Mb/s | AV2 VMAF mean / min | NEG mean AV1 / AV2 |
|---|---:|---:|---:|---:|---:|---:|
| Stationary chart | 500 | 2.715 | 93.330 / 92.727 | 0.191 | 95.158 / 94.709 | 91.833 / 91.243 |
| Short exposure, high gain | 90 | 2.161 | 91.293 / 91.037 | 0.166 | 92.001 / 91.684 | 89.693 / 89.181 |
| Color bars and return | 240 | 1.995 | 93.341 / 92.418 | 0.177 | 95.216 / 94.772 | 91.801 / 91.667 |
| Exposure step and return | 240 | 2.547 | 92.493 / 91.188 | 0.214 | 93.882 / 91.839 | 90.960 / 90.425 |

Both codecs exceeded 90 on all 1,070 frames with vmaf_v0.6.1.
On the [No Enhancement Gain check](av2-quality-replay.md), which
discounts sharpening, AV1 scored higher on all four scenes. Both
high-gain means fell below 90 under that model. Short exposure with
high gain is a proxy for low light. These camera tests used the
chart, sensor controls and color bars. The hand sweeps below are
recorded inputs.

### What changed relative to burst

The previous burst **software model** encoded the exact new raw inputs.
Detail measurements are from the FPGA. Paired peaks use 30 consecutive
native packets. The adjacent packet columns show why a smaller average
still allows a large instantaneous burst.

| Scene | Burst mean → detail Mb/s | Burst peak → detail Mb/s | Burst → detail max bytes | AV1 FPGA peak Mb/s |
|---|---:|---:|---:|---:|
| Chart | 0.208 → 0.191 | 0.611 → 0.555 | 72,217 → 65,127 | 2.895 |
| High gain | 0.183 → 0.166 | 0.478 → 0.428 | 55,529 → 47,781 | 2.246 |
| Color bars | 0.356 → 0.177 | 1.274 → 0.555 | 83,098 → 65,153 | 3.211 |
| Exposure change | 0.317 → 0.214 | 0.944 → 0.556 | 72,274 → 65,237 | 3.043 |

On the exposure test the new keys arrived at indices 93 and 192,
one frame earlier than burst. They scored 94.994 and 97.486. The
minimum score rose from 86.986 to 91.839. On the color-bar cuts the
keys moved from 70 and 146 to 69 and 145, and the minimum rose from
91.498 to 94.772. Mean standard VMAF fell by 0.032 on the stationary
chart and by 0.066 on the short-exposure chart. The sensor was
restored to exposure 2,000 and gain 928 after testing 600 and 970.
The color-bar generator was turned off.

## Vivado 2026.2 implementation

Both routed designs use a 187.5 MHz encoder clock, zero UltraRAM and
no external encoder memory. Only SCU200 ran on a physical board.
The [22 common sources](../boards/scu200/source/camera/imx477/ports/dual/detail/shared.json)
matched by SHA-256. Both builds had zero routing errors, unclocked
registers and unconstrained internal endpoints.

| Routed design | LUTs | FFs | BRAM36 | DSPs | Setup slack ns | Hold slack ns |
|---|---:|---:|---:|---:|---:|---:|
| [SCU200 dual with PCIe and raw tap](../boards/scu200/source/camera/imx477/ports/dual/detail/scu200/resources.json) | 27,605 | 31,772 | 167.5 | 131 | +0.421 | +0.010 |
| AV2 core within SCU200 | 4,874 | 4,986 | 59 | 50 | — | — |
| [SU45P standalone](../boards/scu200/source/camera/imx477/ports/dual/detail/su45/resources.json) | 9,116 | 9,331 | 64 of 72 | 50 | +1.130 | +0.012 |
| AV2 core within SU45P | 5,010 | 5,222 | 59 | 50 | — | — |

Relative to burst, detail adds 166 LUTs on SCU200 and 186 on SU45P.
Both retain the previous BRAM and DSP counts. Eight BRAM36 blocks
remain on SU45P. Fresh staging reproduced all 32 SU45P inputs
and all 64 SCU200 inputs, including the three platform files wired
from the saved Vivado PCIe example.

**Timing coverage.** Vivado flagged 19 TIMING-16 warnings on SCU200.
Direct [routed PCIe endpoint checks](../boards/scu200/source/camera/imx477/ports/dual/detail/scu200/pci-slack.txt)
found positive slack for all 19, with minimum setup +2.776 ns and
hold +1.801 ns. To repeat the check in the Vivado environment, use
the `codec` directory defined below.

```bash
vivado -mode batch -source ports/av2/check_bar.tcl -tclargs \
    "$codec/project/endpoints.runs/impl_1/xilinx_pcie4_uscale_ep_routed.dcp" \
    "$codec/methodology.rpt"
```

The timing figures apply to constrained paths. CDC and I/O review
remains open. SCU200 and SU45P respectively have 182 and 40 CDC-15
warnings and 15 and 14 TIMING-18 warnings. SCU200 also has one
TIMING-9 warning.

## Hand-motion replay

These four [IMX477 recordings](av2-motion-inputs.md) were used for
development, including the fourth sweep that was originally held out
for the burst profile. The two encoders saw identical raw inputs. Stock
AVM v1.0.0 decoded every picture, and libvmaf vmaf_v0.6.1 scored each
visible 1920 × 1080 crop. Rates count native packets including codec
headers. A peak is the highest sum of 30 consecutive packets in a
single recording converted to Mb/s at nominal 30 fps. Startup counts.

| Take | Burst mean Mb/s | Detail mean Mb/s | Burst peak Mb/s | Detail peak Mb/s | Detail max bytes | Detail mean VMAF | Detail minimum |
|---|---:|---:|---:|---:|---:|---:|---:|
| First, 500 frames | 3.925 | 3.849 | 5.455 | 5.326 | 65,186 | 96.493 | 90.476 |
| Second, 500 frames | 4.212 | 4.127 | 5.668 | 5.464 | 64,909 | 95.754 | 90.091 |
| Third, 500 frames | 3.541 | 3.471 | 5.668 | 5.447 | 64,819 | 95.824 | 90.173 |
| Fourth, 300 frames | 3.487 | 3.377 | 5.783 | 5.614 | 65,001 | 95.799 | 90.198 |

![Packet sizes, rate and VMAF for the fourth hand sweep](av2-detail.svg)

Across all 1,800 frames the largest packet shrank from 72,250 to
65,186 bytes (9.8%). The average rate decreased from 3.825 to 3.743
Mb/s (2.2%) and the worst 30-picture rate from 5.783 to 5.614 Mb/s
(2.9%). Windows exceeding 5.5 Mb/s dropped from **19 to 1** out of
1,684. Mean VMAF rose from 95.972 to 95.986 and the number above 90
increased from 1,798 to 1,800. The original three takes alone went
from 3.893 to 3.816 Mb/s with zero windows above 5.5 Mb/s.

For a second quality check we decoded the same packets again and
verified both decoder output hashes for each take. With the
[VMAF NEG model](av2-quality-replay.md), mean score went from
92.298 to 92.318, with 1,410 and 1,424 of 1,800 above 90 respectively.
The [per-take results](../boards/scu200/source/camera/imx477/ports/dual/detail/motion-neg.json)
include a minimum of 85.864 for detail.

A lower peak still permits some local increases. Of the 1,684 windows,
1,562 were smaller, 63 were unchanged and 59 were larger. For example,
a key moved from index 31 to 32 on the third take. That increased
the rate over frames 32–61 from 3.312 to 3.631 Mb/s. The largest
window on that take still decreased. The controller provides no
strict packet cap or per-frame quality guarantee.

The [uniform AV1 C sweep](av2-motion.md#equal-quality-estimate-on-the-first-sweep)
on the first take brackets the new score of 96.493. Interpolating
between cutoffs 64 and 68 with weights 0.6324 and 0.3676 gives an
estimated 5.261 Mb/s for AV1. Detail AV2 used 3.849 Mb/s, 26.8%
less at that estimated quality. This estimate applies to the first
sweep and the uniform-cutoff model. The [adaptive AV1 measurements](av2-burst.md#motion-replay)
were at a different quality setting.

### Separate transcode check

The [additional hand-motion test](../boards/scu200/source/camera/imx477/ports/dual/detail/transcode.json)
used camera recording `20261215-101309-428871` with 500 different
frame hashes. Only the AV1 bitstream remained. The test used libdav1d
output as the reference for both AV2 software profiles. It measures
additional transcode loss. The original raw comparison is unavailable.

| Profile | Mean Mb/s | Peak Mb/s | Max bytes | Mean VMAF | Minimum | Above 90 |
|---|---:|---:|---:|---:|---:|---:|
| Burst | 3.965 | 5.772 | 69,146 | 94.099 | 80.321 | 465/500 |
| Detail | 3.837 | 5.694 | 66,592 | 94.082 | 80.318 | 467/500 |

Stock AVM matched all 1,000 reconstructed frames across both streams.
For this proxy, decode the original AV1 IVF using `libdav1d` with
`-vf crop=1920:1080:0:0 -fps_mode passthrough -pix_fmt yuv420p -f rawvideo`.
For each picture append eight luma rows and four rows per chroma
plane at the end of their respective planes, all filled with byte
128. Use the padded file as `raw` below.

## Changes inside the FPGA

* **Selective key coefficients.** Keep the first horizontal and
  vertical AC positions eligible on every 16 × 16 luma block.
  After those, suppress magnitude-one coefficients until a magnitude
  above one has appeared in the scan. This one-bit decision is causal.
  The existing scan limits of 25 or 12 under pressure still apply.
  Larger levels retain the original 32 KiB exception store.
* **Refresh during sustained motion.** After a key smaller than
  40 KiB, allow an extra refresh from the fourth inter picture onward.
  Both the preceding and current inter must cost at least 17 KiB
  and the cost must be increasing. The previous 29 raw tile lengths
  must sum to less than 600 KiB. Inter cost includes the existing
  five-byte allowance per merged superblock. The previous 22 KiB
  unconditional trigger and the 30/120-picture intervals remain.
* **Early exposure decision.** Collect one Y sample per four pixels
  in the first eight rows. Each of four 480-pixel-wide regions supplies
  960 samples. If all four regional means change by at least 16 levels
  in the same direction from the previous frame, code this picture
  as a key. The decision precedes the first transform block. Changes
  confined to lower rows can escape this detector. A broad object
  crossing the top edge can trigger a key.
* **Earlier entropy output.** The superblock queue starts releasing
  the written prefix as soon as a split is certain. Keys always
  split. An inter region can start as soon as any coefficient is
  nonzero. A wholly skipped region still waits for all 16 blocks.
  The change preserves output stability under backpressure.

## Verification and limits

The [replay evidence](../boards/scu200/source/camera/imx477/ports/dual/detail/replay.json)
tracks input, decoder, native stream and visible output hashes. The
first three frames of the first recorded sweep produced RTL tiles of
65,153, 144 and 134 bytes for a key and two inters. The native packets
with headers were 65,186, 155 and 145 bytes. The public regression
uses different pixels. AVM matched every visible sample. The first key
emitted its first byte at cycle 42,477 (0.227 ms at 187.5 MHz),
down from cycle 171,984 (0.917 ms). Complete diagnostic records
still reach the host at DMA completion.

Timed RTL replay covered all 1,800 hand-motion frames and 480
frames of color-bar and exposure transitions. No pixel stalls or
aborts occurred. Maximum FIFO occupancy was one word. The latest
last byte arrived at cycle 3,008,582 (16.046 ms), within the shortest
frame period of 6,249,107 cycles. The archived chart and short-exposure
replays use the software model and stock decoder. The physical
measurements above use fresh J31 captures.

The 14-frame public regression checks rising, equal and falling
costs plus changes of exactly 16 brightness levels. It produced
keys at 0, 5, 6 and 8. A separate abort and recovery test passed
both rolling thresholds, interrupted a pressured key, and reproduced
the cold-start key and inter bytes after restart. The paired PCIe
transport and eight public cam8 vectors passed. Icarus covered both
queue modes, held outputs, partially filled banks, detector threshold
boundaries, idle clocks and interrupted measurements.

The [high-contrast synthetic input](av2-motion-inputs.md) still
exceeds the real-time limits. The 1,024-word standalone queue filled
on the first frame at cycle 1,127,815. The 32,768-word dual queue
filled at line 570. With source backpressure all 96 planar pictures
matched AVM at 15.276 Mb/s and 55.725 mean VMAF. Those are offline
figures. The camera path cannot sustain this input.

## Reproduction

For the design rationale, see the [literature review](av2-review.md)
and [AV2 profile and decoder notes](av2-spec.md).
Use the [camera build prerequisites](../boards/scu200/source/camera/imx477/ports/dual/README.md#build-and-program),
the pinned AV1 assets, Vivado 2026.2, Verilator, Icarus, Python 3.11
or later, NumPy, libdav1d, the `vmaf` executable on `PATH` and stock
AVM v1.0.0. Run the following from the
repository root. Set `SCU200_AV1_FIXED_ASSETS` as documented in the
camera build. Install the host tools in the camera Python environment.
If simulation and host tools use separate environments, put the work
directory on the volume shared by both.

The live notebook streams in memory. For the 500-frame offline
test allow about 7.8 GB for raw, visible and decoded I420 files,
plus temporary space for the models and scores. Use a separate
volume for `--output` on the burst comparison if space is tight.

```bash
set -euo pipefail
camera="$PWD/boards/scu200/source/camera/imx477"
av="$PWD/codecs/av2"
mkdir -p "$camera/build"
work=$(mktemp -d "$camera/build/detail.XXXXXXXX")
python3 -B "$av/verify/test_burst_units.py"
python3 -B "$av/verify/test_luma_step.py"
python3 -B "$av/verify/sequence.py" "$work/key" --detail
AV2_DETAIL=1 AV2_SIMULATOR="$work/sim" bash "$av/verify/stream.sh" \
    "$work/key/three.i420" "$work/rtl" --timed --stalls
python3 -B "$av/verify/sequence.py" "$work/key" --detail \
    --source "$work/key/three.i420" --rtl "$work/rtl"
python3 -B "$av/verify/test_detail_sequence.py" --simulator "$work/sim"
python3 -B "$av/verify/test_burst_recovery.py" --detail --simulator "$work/sim"
python3 -B "$av/verify/test_ac_recovery.py" --simulator "$work/sim"
```

`AV2_DETAIL=1` enables AC, motion and burst as well. Set all four
parameters explicitly for a direct `av2_stream` instantiation.
The public vectors exercise the protocol without private camera data.
For long tests assign `raw` to a local padded 1920 × 1088 I420 file.
The simulations preserve input line cadence and exercise output stalls.
`--skip-idle` shortens the idle period following retirement. Omit it
to simulate all blanking cycles. The rolling history crosses keys,
so replay each take continuously. The `--hash-only` flag processes
every decoded sample while avoiding a second I420 file.

```bash
python3 -B "$camera/verify/motion_replay.py" "$raw" "$work/model" --scene motion --detail
"$work/sim" "$raw" "$work/timed" --timed --stalls --skip-idle
python3 -B "$av/verify/replay_tiles.py" "$work/sim" "$work/model/detail" \
    "$work/timed" --timed --existing --hash-only
python3 -B "$camera/verify/burst_compare.py" --model --detail "$work/model" --output "$work/replay"
```

Build the two routed images in separate stages. The standalone
source check requires all common encoder and camera files to match.
Verify the selected profile before programming.

```bash
cd "$camera"
bash ports/av2/build.sh detail route | tee "$work/scu.log"
bash ports/av2/build.sh detail45 route | tee "$work/su.log"
stage=$(sed -n 's/^AV2_BUILD_PASS //p' "$work/scu.log")
small=$(sed -n 's/^AV2_BUILD_PASS //p' "$work/su.log")
test "$(cat "$stage/detail.txt")" = profile=80380650
python3 -B ports/av2/check.py "$small" --paired "$stage"
(cd "$stage" && sha256sum --quiet -c source.sha256 image.sha256)
(cd "$small" && sha256sum --quiet -c source.sha256 image.sha256)
codec="$stage/work/vivado-prores.stream/codec"
```

Follow [SCU200 startup](../boards/scu200/source/camera/imx477/ports/av2/README.md#scu200-startup)
with the dual image and its own probes, then select `startup30`.
Run one camera client at a time. The live preview samples VMAF
asynchronously. The finite paired benchmark scores every frame and
replays the burst profile on the identical raw inputs.

```bash
python3 -B verify/dual_notebook.py "$work/live" --frames 900 --profile detail
python3 -B verify/dual_capture.py "$work/chart" --camera "$codec/codec_shell.pdi" \
    --profile detail --frames 500 --scene chart --buffer
python3 -B verify/av2_check_capture.py "$work/chart"
python3 -B verify/dual_report.py "$work/summary.json" "$work/chart" --neg
python3 -B verify/burst_compare.py --detail "$work/chart" --output "$work/comparison"
```

Inspect `$work/comparison/chart/frames.csv` and `results.json`
for individual packet sizes, all full 30-frame windows, quality and
stream hashes. The [controlled sensor tests](../boards/scu200/source/camera/imx477/ports/dual/README.md#controlled-sensor-changes)
exercise cuts and high gain. The three earlier cam8 profiles remain
available as `dual`, `motion` and `burst`.
