# Live AV1 and AV2 on the same SCU200

[Drone 3 LPDDR5 replay](playback/DRONE3.md) · [Pilot and Event profiles](playback/profiles/README.md) · [Record a 20-second MP4](../../camera-av1-av2-low-latency.ipynb) · [Live graphs](../../camera-av1-av2-live.ipynb) · [Bitrate comparison](../../../../../../../docs/av-bitrate.md) · [Camera setup](../../README.md#start-j31-and-open-a-notebook)

Use **cam8** for simultaneous AV1 and AV2 from the J31 IMX477 on SCU200
Rev B. The loaded [detail image](../../../../../../../docs/av2-detail.md)
(profile 6) remains the default. To try [adaptive AV2](../../../../../../../docs/av2-adaptive.md)
(profile 7), [build and load the adaptive image](#build-and-program).
It keeps detail's quantization and refresh decisions while updating
entropy probabilities within each tile. The [adaptive review notebook](../../camera-av2-adaptive-review.ipynb)
lets you compare the two profiles offline without changing the board.
The [earlier review](../../camera-av2-burst-review.ipynb) covers burst and detail.

### Record a paired video

Open the [low-latency recorder](../../camera-av1-av2-low-latency.ipynb)
in **Python (SCU200 Camera)**, close other camera clients and run the
single cell. The default 600 pairs give 20 seconds at 30 fps. Use
`frames = None` for manual stop. Compressed packets stay in memory until
export. Interrupt once while capturing to save a shorter run. Let the
export finish before restarting the kernel.

The live panel can skip outdated previews. The recorder keeps each
compressed pair and the header readings before that decision. After
releasing cam8 it decodes both streams into a 1280 × 478 H.264 MP4
with FFmpeg and libx264. Each movie has its own timestamp in
`build/recordings/`. Bitrates and VMAF describe the native streams.
Warm-up dashes, sampling and score lag appear in the movie. The raw
reference is never saved. The notebook output embeds the finished movie,
so clear its output before sharing the notebook without the recording.

The [600-pair recording check](detail/recorder.json) used the physical
J31 camera on a stationary chart, cam8 detail and PCIe at 8 GT/s ×4.
The sensor delivered 30.004 fps with no missing IDs. Jupyter received
598 previews. The exported MP4 decoded to all 600 frames at 30 fps.
Median DMA completion to preview submission was 16.86 ms and p95
was 21.30 ms, excluding exposure, FPGA work and browser display.
The scorer checked 288 pairs with a median lag of 13 frames.

Run the same finite test from the IMX477 directory with the camera idle
and a fresh results directory.

```bash
python3 -B verify/dual_notebook.py build/check-recording --low-latency --frames 600 --profile detail
```

### Watch continuously with graphs

Close other camera clients and select **Python (SCU200 Camera)**.
After upgrading the host code, restart the kernel once to clear cached
modules. Run the single code cell. The same monitor reads the camera
footer and shows **AV2 detail** or **AV2 adaptive** beside the J31 frame
ID. It also recognizes [burst](../../../../../../../docs/av2-burst.md),
[motion](../../../../../../../docs/av2-motion.md) and the original Q80 image.
Interrupt the kernel to stop or set `frames = 300` for ten seconds.
The single-codec notebooks use cam6 for AV1 and cam7 for AV2.

Each panel shows the session peak over complete
30-frame windows, including startup, using nominal 30 fps. The current packet
size and largest packet since startup are shown in decimal kB alongside
the sensor-timed rolling rate.

The left and right pictures are decoded by libdav1d and stock AVM
v1.0.0 respectively. They share a sensor ID. The traces use one vertical
scale and retain five seconds of readings. A gold mark identifies
each key on the timeline. The AV2 rate difference at the top is
100 × (AV2 / AV1 − 1). Each codec also shows the current packet
size in decimal kB and its picture type, KEY or INT. Rates count native packets,
including codec headers, for up to 30 sensor intervals. VMAF uses both
full-resolution decodes and the same visible 1920 × 1080 reference.
The preview shows the mean of the latest 30 scored pairs and the frame
lag to the most recent score. **SAMPLED** means some batches were skipped
to keep playback responsive. Both streams use exactly the same samples.
A complete benchmark below scores every picture offline.

## Final SCU200 cam8 image

This section records the original Q80 image and its latency. For the
current image, see the [detail hardware measurements](../../../../../../../docs/av2-detail.md#live-scu200-results).

The 32,768-word FIFO build has PDI SHA-256
`2cbc1fc539e59db6da6778bcdd8efabe5f63b7c899ab9eb12a137de2db1a563b`.
Of the 59 staged inputs, only `platform/imx477_av1_request.sv` changed.
Its FIFO depth increased to absorb camera bursts. No other camera
or encoder RTL, constraints or header templates changed.

The [full physical results](hardware.json) include both accepted takes,
the live notebook and excluded runs. The board returned at Gen3 ×4 with
the same driver and reported the expected IMX477 ID and startup30
timing. The first key and two inter frames decoded in both codecs.
All 740 packets per codec in the two scored takes matched their
respective independent models, including visible reconstruction checks.

| Same J31 frames | AV1 Mb/s | AV1 VMAF mean / min | AV2 Mb/s | AV2 VMAF mean / min | AV2 above 90 |
|---|---:|---:|---:|---:|---:|
| Chart, IDs 5785–6284 | 2.809 | 93.472 / 92.822 | 0.829 | 95.351 / 94.864 | 500 of 500 |
| Chart to bars and back, IDs 5238–5477 | 2.062 | 93.441 / 92.539 | 1.001 | 95.359 / 89.779 | 238 of 240 |

Both accepted takes ran at 30.004 fps with zero missing IDs. On the
chart the AV2 rate was **70.48% lower** with **1.879 points higher**
mean VMAF. In the additional VMAF NEG check AV1 scored 91.956 and AV2
91.242. The [rate analysis](../../../../../../../docs/av-bitrate.md)
shows the opposite variability result on the sensor bars test. AV2
scored 89.983 at index 65 and 89.779 at 139. Next-frame keys at
indices 66 and 140 restored the reference after each transition.

**Live notebook.** The Ryzen 7 H 255 host decoded 1,800 consecutive
pairs at 30.004 fps, with zero missing IDs and one skipped preview
update. The notebook scored 906 pairs including the final drain.
Median and p95 lag of the latest live score were 17 and 22 frames.
The measured interval from DMA completion to Jupyter preview submission
was **29.27 ms median and 39.95 ms p95**. It excludes exposure, FPGA
processing, frontend buffering and physical display. In the separate
500-picture benchmark, median time from the first camera word to the
first and last accepted bytes was 0.457 / 15.903 ms for AV1 and
0.229 / 15.760 ms for AV2. Median DMA completion to packet readiness
for both codecs was 2.548 ms.

**Capture limits.** The new image passed the transition that caused
EIO on the earlier design. Two disk-writing attempts later lost three
and seven sensor IDs after 235 and 230 complete pairs respectively.
Both had already returned from bars. The parser rejected these takes.
The cause of those later gaps is unresolved. The successful runs used
`--buffer` to retain a finite benchmark in host RAM until the last DMA
completion, then hashed and wrote the results. No host pixel data is
returned to the FPGA. Live viewing requires no recording.

## Camera measurements on the first image

[Full 1,024-word results](first-hardware.json) · [Rate traces](../../../../../../../docs/av-bitrate.md)

The first cam8 image used a 1,024-word input FIFO. The following
measurements belong to that image. The later build increases the
camera queue without changing either encoder.

The physical SCU200 Rev B ran the volatile JTAG image with PDI SHA-256
`1812d8aba7166d7b353dc7ad792e79aa7afe0f1cd9de7381212ace2331118103`.
DONE was high and the endpoint returned at 8.0 GT/s ×4. The J31
sensor reported ID 0x0477, 2,333 lines and 12,000 clocks per line
at startup30. Exposure was 2,000 lines with gain code 928.

The camera delivered **1,800 consecutive pairs at 30.004 fps** in the
live Jupyter test. The host decoded both 1080p streams and submitted
all 1,800 preview panels. Measured DMA completion to preview submission
was **28.84 ms median, 39.45 ms p95**. This excludes camera readout,
FPGA processing, physical display and frontend buffering. The Ryzen 7 H
255 host scored 906 pairs including the final drain. Median live score
lag was 17 frames, p95 22. The scorer updates behind the video. The
notebook summary for this 60-second take was 2.765 Mb/s and 93.451 VMAF
for AV1, 0.800 Mb/s and 95.437 VMAF for AV2. Rates cover all packets.
Quality means here cover only the matched scored pairs.

The separate [500-picture chart comparison](../../../../../../../docs/av-bitrate.md)
includes every frame. All 500 AV2 scores exceeded 90. Both encoders
used identical key positions. AV2 used 69.90% fewer native bytes with
2.008 points higher mean standard VMAF. In separate continuous file
decodes on this host, AVM v1.0.0 reached 58.1 fps and FFmpeg with
libdav1d reached 739.3 fps. Those are throughput measurements on the
static chart with file I/O, separate from live notebook timing.

| Median interval on the 500-pair take | AV1 | AV2 |
|---|---:|---:|
| First accepted camera word to first accepted entropy byte | 0.457 ms | 0.229 ms |
| First accepted camera word to last accepted entropy byte | 15.903 ms | 15.760 ms |
| DMA completion to both native packets ready | 1.193 ms | 1.193 ms |

Device and host intervals start from different events. The camera tick
counter and host monotonic clock have no common epoch. These measurements
do not establish glass-to-glass latency.

The two controlled exposure tests ran on the same hardware. For the
90-frame high-gain capture, exposure was 600 lines and gain code 970.
The 240-picture step went from 2,000 / 928 to 600 / 970 and back.
The script restored the original controls and verified readback.
This is an exposure proxy for low light. Ambient lighting was not
independently varied. All three captures had zero missing IDs at
30.004 fps. The independent AV1 and AV2 models reproduced all 830
packets per codec and both stock decoders matched the modeled pictures.

| Input | AV1 Mb/s | AV1 mean / min VMAF | AV2 Mb/s | AV2 mean / min VMAF | AV2 above 90 |
|---|---:|---:|---:|---:|---:|
| Chart | 2.751 | 93.443 / 92.868 | 0.828 | 95.451 / 94.924 | 500 of 500 |
| High gain | 2.196 | 91.369 / 91.039 | 0.802 | 92.178 / 91.774 | 90 of 90 |
| Step and return | 2.615 | 92.664 / 91.149 | 0.970 | 94.225 / 88.410 | 239 of 240 |

At the exposure return, the first affected inter picture scored 88.410
at index 176. The next picture was a key. Quality above 90 on every
picture is still an open target. VMAF NEG ranked AV1 higher on all
three takes. On the static chart it scored AV1 **91.954** and AV2
**91.274**. The [AV2 profile enhances selected AC coefficients](../../../../../../../docs/av2-quality-replay.md).
The standard VMAF increase does not establish an advantage on all
quality measures or scenes.

### Why the input queue changed

The first two attempts to switch the IMX477 to its internal bars
failed after 65 and 63 complete pictures. The driver returned EIO
and the request error indicator latched on the first failure. Both
attempts were excluded. Both times the script confirmed that sensor
bars were disabled on exit. In [timed RTL simulation](timed/README.md),
a prior exact-input chart-to-bars transition exhausted the 1,024-word
queue at line 557 and a 16,384-word queue at line 887. The input FIFO
needed 21,118 words on the cut and 6,460 on return. The AV1 core
held the shared input while AV2 remained ready. The new depth of
32,768 words absorbs that tested burst. Each entry contains a 32-bit
camera word and two control bits. The test also passed with just
one 64-bit output transfer allowed every six clocks. Arbitrary inputs
and long host stalls can still exhaust a finite buffer.

## What runs on the FPGA

```mermaid
flowchart LR
    Camera["IMX477 · J31"] --> ISP["CSI-2 and ISP<br/>1920 × 1080 at 30 fps"]
    ISP --> Gate["One accepted pixel word"]
    Gate --> AV1["Adaptive AV1<br/>private key reference"]
    Gate --> AV2["AC AV2 Q80<br/>private key reference"]
    AV1 --> Mux["Interleaved 128-byte records"]
    AV2 --> Mux
    Gate -. One raw tap .-> Mux
    Mux --> DMA["cam8 · PCIe Gen3 ×4"]
    DMA --> CPU["Headers and decoding<br/>paired VMAF and display"]
```

[The adapter](stream_pair.sv) waits for both cores and the raw tap to
accept each input word. The unchanged adaptive AV1 and AC AV2 cores
run at 187.5 MHz with independent on-chip references, transforms,
entropy coders and key decisions. Each queue holds 256 64-bit words.
The adapter emits tile records as soon as they fill. The faster core can
finish first without seeing a second end-of-frame event. DMA publishes
the result after the last record and footer. Host packetization therefore
waits for both tiles. An abort invalidates the entire pair.

The diagnostic has no LPDDR or host feedback path. Only the SCU200
sends the raw copy for measurement. The standalone SU45P images remain
single-codec builds. The two unmodified encoder cores alone exceed
the SU45P's 72 BRAM36s and 96 DSPs.

## Integrated Vivado results for the 32,768-word build

Vivado 2026.2 build 6713330 routed the full design for
**XCSU200P-SBVA1024-2-E** at 187.5 MHz. The worst setup and hold
slacks were **+0.614 ns** and **+0.010 ns**. The report shows zero
routing errors, unclocked pins and unconstrained internal endpoints.
The adapter row includes the two tile FIFOs and common raw tap.

| Routed component | LUT | FF | BRAM36 | DSP |
|---|---:|---:|---:|---:|
| Adaptive AV1 | 13,087 | 13,188 | 51.5 | 81 |
| AC AV2 | 4,118 | 4,411 | 59 | 50 |
| Adapter | 1,062 | 724 | 0 | 0 |
| Remaining camera, PCIe and clock logic | 8,593 | 12,877 | 57 | 0 |
| Whole image | 26,860 | 31,200 | 167.5 | 131 |
| SCU200 utilization | 26.90% | 15.63% | 87.24% | 34.11% |

[Hierarchical results](resources.json) · [59 staged files](source.sha256) ·
[Image and report hashes](image.sha256). UltraRAM use was zero.
Vivado reported 182 CDC-15 warnings, 15 TIMING-18 warnings, one
TIMING-9 and no TIMING-16 warnings on the final design. The earlier
1,024-word image had 18 TIMING-16 warnings, checked individually from
PCIe CORECLK with at least +2.742 ns setup and +2.322 ns hold. The build retains the
warnings for review. The tightest hold margin across the whole design
is 10 ps. Recheck it on any rebuild.

## Build and program

Use the [AV1 asset instructions](../../README.md#prepare-the-build)
to generate `fixed-cdfs.hex` and `generated_dct.sv`. Export the same
absolute `SCU200_AV1_FIXED_ASSETS` directory. Install the
[AV2 decoder and toolchain](../av2/README.md#reproduce-the-first-decoder-proof)
and [host dependencies](../../../../../../../docs/av2-host.md#live-scu200-diagnostic).
Use Vivado 2026.2 with the SCU200 device files. Start at repository root.
The commands below build detail by default. For profile 7, change
`profile=detail` to `profile=adaptive`. A build leaves the loaded image
in place until you program the board. Earlier versions remain available
as `dual` (Q80), `motion` and `burst`.

```bash
set -euo pipefail
cd boards/scu200/source/camera/imx477
mkdir -p build
profile=detail
bash ports/av2/build.sh "$profile" route | tee build/dual-route.log
stage=$(sed -n 's/^AV2_BUILD_PASS //p' build/dual-route.log)
test "$(cat "$stage/dual.txt")" = cam8
case "$profile" in
    detail)   test "$(cat "$stage/detail.txt")" = profile=80380650 ;;
    adaptive) test "$(cat "$stage/adaptive.txt")" = profile=80380750 ;;
esac
python3 -B ports/av2/check.py "$stage"
(cd "$stage" && sha256sum --quiet -c source.sha256 image.sha256)
codec="$stage/work/vivado-prores.stream/codec"
```

For PCIe TIMING-16 warnings, check the actual paths after routing with
`vivado -mode batch -source ports/av2/check_bar.tcl -tclargs "$codec/project/endpoints.runs/impl_1/xilinx_pcie4_uscale_ep_routed.dcp"`.
Follow [SCU200 startup](../av2/README.md#scu200-startup) with this
**dual** `$codec` PDI and matching probes. Keep a recovery image. Use
volatile JTAG with the endpoint idle. Reprobe the existing
`scu200_transcode` driver after changing the image because it reads the
input format at probe. Confirm Gen3 ×4, then use `startup30` and open
the cam8 notebook.

## Reproduce the tests

The public stimulus requires no camera media. Run from the same camera
directory with Verilator 5, Icarus, NumPy, libdav1d, AVM and libvmaf.
To skip implementation, obtain a fresh `stage` with
`stage=$(bash ports/av2/build.sh detail stage | sed -n 's/^AV2_STAGE_OK //p')`.
For profile 7 replace `detail` with `adaptive` in the stage command and
the `--profile` argument below.

```bash
set -euo pipefail
python3 -B ports/av2/test_pcie.py "$stage" --cam8
python3 -B verify/test_cam8.py
python3 -B -S verify/test_cam8.py
python3 -B verify/test_dual_monitor.py
work=$(mktemp -d "$PWD/build/dual.XXXXXXXX")
python3 -B ports/dual/vectors.py "$work/input.i420"
verilator --cc --exe --build --top-module stream_pair -j 4 -Wno-fatal \
    --Mdir "$work/obj_dir" "$stage"/rtl/*.sv "$stage/platform/stream_pair.sv" \
    "$PWD/ports/av2/pair.cpp"
(cd "$work" && obj_dir/Vstream_pair --dual)
python3 -B verify/dual_capture.py "$work/check" --sim "$work" --scene stripes --profile detail
python3 -B ports/dual/check_vectors.py "$work/check"
python3 -B verify/dual_monitor_replay.py "$work/check" --batch 8
```

The Verilator test injects a reset under backpressure, a bad camera
verdict and a pattern change. It then checks a key and two inter
pictures, chroma, stripes, independent refreshes, source retirement,
output stability under randomized stalls and the common DMA key flag.
The [vector checker](check_vectors.py) compares AV1 packet and decode
hashes against the adaptive C oracle and every AV2 packet and decoded
sample against the block model. The PCIe test separately exercises the
BAR, two slots, fences, capacity, stale command rejection and recovery.

### Simulation evidence

The [cam8 simulation log summary](simulation.json) covers 74 paired
pictures with output stalls. All 8 public stimulus pairs, 12 cut pairs
and 54 motion pairs passed raw and coded checks. Each stream was
continuously decoded and scored independently. Synthetic sensor timestamps
are only test metadata. None of these rows measures real camera throughput.

| Input | AV1 keys | AV2 keys | AV1 Mb/s / mean VMAF | AV2 Mb/s / mean VMAF |
|---|---|---|---|---|
| Generated stripe and chroma test | 0 | 0, 4, 6 | 1.934 / 99.036 | 8.586 / 99.036 |
| Spliced camera cut | 0, 7 | 0, 7 | 4.978 / 95.675 | 6.068 / 96.017 |
| Motion excerpt | 0, 30 | 0, 8, 38, 48 | 6.882 / 96.374 | 6.564 / 95.423 |

The 54 motion pairs use zero-based frames 39–92 of the archived J31
motion recording. Both reference streams had a key at 39. The new RTL
matched the cam6 hardware and the AC AV2 replay byte for byte with
`--offset 39`. This is a stress excerpt for mismatched key decisions.
Use the [whole 500-frame motion take](../../../../../../../docs/av-bitrate.md)
to assess bitrate variation. For the cut, the simulator kept running
across the splice. We used a continuous adaptive AV1 oracle and the
AC AV2 replay as references because the two original cam6 recordings
restart their encoder histories independently.

## Benchmark both hardware outputs

These commands acquire the camera in sequence. Choose new directories.
The live test retains a local notebook and a JPEG. The second run writes
one raw I420 reference and two native streams in IVF, then decodes and
scores every frame. Allow about 8 GB for a 500-picture run and its
temporary decode. The optional `--buffer` flag uses about 1.6 GB
of host memory for 500 pictures. Keep recordings under the ignored build directory.

```bash
python3 -B verify/dual_notebook.py build/dual-live --frames 1800
python3 -B verify/dual_capture.py build/dual-chart --camera "$codec/codec_shell.pdi" \
    --buffer --frames 500 --scene chart
python3 -B verify/dual_monitor_replay.py build/dual-chart
python3 -B verify/av2_check_capture.py build/dual-chart
python3 -B verify/dual_report.py build/dual-summary.json build/dual-chart --neg
python3 -B verify/dual_plot.py build/dual-chart build/dual-chart.svg
```

Inspect `stats.json` in the live folder and `results.json` in the
capture folder. The scorer verifies raw and packet hashes, frame order,
coded geometry and common input before comparing VMAF. Replay checks
the live rates, submitted full-resolution pictures and sampled VMAF
scores against the continuous decode. To check an existing capture use
`--rescore` in place of `--camera PATH`. Optional `--av1 FILE --av2 FILE
--offset N` compares packets against reference IVF windows starting on
a common key. A simulated input directory needs `input.i420` and
zero-based numbered `.cpr8` files from the test driver.

## CPR8 wire format

Four request bytes spell `cam8`. A completion contains interleaved
records and a footer. Each record is an unsigned little-endian 64-bit
tag and 128 payload bytes. Tag 0 carries the 24,480 records of the
original camera word order. Tag 1 carries AV1 and tag 2 carries AV2.
The last record of each entropy tile is zero padded independently.
The two tiles together may use at most 6,360 records within the
4 MiB DMA limit. The final 64 bytes are little-endian.

| Byte offsets | Field |
|---|---|
| 0, 8 | Sensor ID and capture timestamp, both 64-bit |
| 16, 20 | 187,500,000 Hz and flags, both 32-bit |
| 24, 28 | AV1 first and last accepted entropy byte cycle |
| 32, 36, 38 | Four bytes CPR8, 16-bit version 8 and 16-bit size 64 |
| 40, 44 | AV1 and AV2 unpadded tile byte counts |
| 48, 52 | AV2 first and last accepted entropy byte cycle |
| 56, 60 | 3,133,440 raw bytes and profile `0x80380750` (adaptive), `0x80380650` (detail), `0x80380550` (burst), `0x80380450` (motion) or `0x80380350` (Q80) |

Cycles start at the first accepted camera word. Counts, cycles and
profile are 32-bit. Flag bits 0 and 2 mark AV1 and AV2 keys. Bit 1 is
the FPGA pattern indicator, rejected by the [camera parser](../../host/cam8.py).
All remaining flag bits must be zero. Both streams must begin with
a key. The parser checks padding, record counts, monotonic timestamps,
consecutive IDs and separate key ages. Restart after a failure to
recover both reference histories.

### Controlled sensor changes

Use the [J31 transition procedure](../../../../../../../docs/av2-hardware.md)
with the matching cam8 probes and replace the cam7 recording command
with the command below. Start the capture when the sensor procedure
reports `J31_GROUP_START`. Run the benchmark again in a new directory
with `av2-exposure` for the exposure change. Require readback of the
initial exposure and gain or `J31_COLOR_BARS_OFF` before returning to
the notebook. The FPGA pattern generator remains disabled.

```bash
python3 -B verify/dual_capture.py build/dual-bars --camera "$codec/codec_shell.pdi" \
    --buffer --frames 240 --scene color-bars
```
