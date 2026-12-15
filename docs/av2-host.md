# J31 AV2 streaming and paired benchmarks

[Stream AV2](../boards/scu200/source/camera/imx477/camera-av2-low-latency.ipynb) · [Paired VMAF](../boards/scu200/source/camera/imx477/camera-paired-su45-av2.ipynb) · [Archived DC measurements](../boards/scu200/source/camera/imx477/verify/av2-results.json)

## Select the right comparison

For simultaneous FPGA encoding and paired live viewing, use
[cam8](../boards/scu200/source/camera/imx477/ports/dual/README.md).
The cam7 instructions below apply to the single AV2 image.

The SCU200 cam7 image uses **layout 3**. The FPGA can code up to 35 luma AC coefficients per 16 × 16 block in addition to DC. Chroma uses DC only. The processor reads the layout from the CPR7 footer and adds AV2 headers. Both notebooks also accept the earlier **layout 2** DC-only image. A recording must use one layout throughout.

| Question | Evidence |
|---|---|
| How do I stream or score the current image? | [Live diagnostic instructions](#live-scu200-diagnostic) and the [hardware report](av2-hardware.md) |
| How does luma AC compare with the original AV1 camera bytes? | [AC model replay and VMAF results](av2-quality-replay.md) on the same archived cam6 inputs |
| How did the earlier DC-only image perform? | [Physical layout 2 measurements](#archived-layout-2-on-scu200-rev-b) and [DC-only replay](#archived-av1-captures-replayed-into-dc-only-av2) |

The [layout 3 RTL defaults](../codecs/av2/rtl/av2_ac_predict.sv) correspond to **25 / 3 / 32** in the [AC replay table](av2-quality-replay.md#operating-points). This setting enhances larger coefficients. The paired notebook reports standard VMAF. The offline replay also reports VMAF NEG to assess how much the enhancement affects the comparison.

The original **2.739 Mb/s, 93.448 VMAF** reference comes from 500 chart frames recorded with the cam6 AV1 FPGA. For a new cam7 recording, replay its exact I420 input through the calibrated AV1 model. The paired notebook checks that the reference hashes match before comparing scores. This keeps a different take of the same scene out of the comparison.

## Archived layout 2 on SCU200 Rev B

**The earlier DC-only FPGA sustained 1080p30 and fell well short of the AV1 quality target.** On the 500-frame take, native AV2 used 74.0% fewer bytes and lost 86.77 mean VMAF points against the adaptive AV1 model on the same input. This is a quality regression. The AC detail missing from each 16 × 16 luma block cannot be recovered by tuning refresh or DC thresholds.

These four recordings used the physical cam7 PCIe diagnostic and IMX477 at J31. The PDI SHA-256 is `1567578b0de2c8e4dc9118d0a55931e94c8b17b038901597ca4841532896a263`. All 1,070 native AV2 packets matched the model byte for byte. The stock AVM v1.0.0 decoder matched every reconstructed visible sample. The adaptive AV1 C model replayed the exact same padded I420 inputs. It first reproduced all 500 native packets from the earlier cam6 chart recording.

| Physical cam7 take | Frames / IDs | FPS / missing IDs | AV2 Mb/s | AV2 mean / p5 VMAF | AV1 model Mb/s | AV1 mean / p5 VMAF |
|---|---:|---:|---:|---:|---:|---:|
| Startup exposure | 500 / 66–565 | 30.004 / 0 | 0.718 | 6.697 / 6.269 | 2.760 | 93.465 / 93.363 |
| 600 exposure lines, gain code 970 | 90 / 1472–1561 | 30.004 / 0 | 0.712 | 14.981 / 14.533 | 2.156 | 91.293 / 91.151 |
| Exposure down and back | 240 / 5824–6063 | 30.004 / 0 | 0.822 | 9.957 / 6.248 | 2.594 | 92.639 / 91.269 |
| Sensor color bars and back | 240 / 8390–8629 | 30.004 / 0 | 0.864 | 25.452 / 6.239 | 2.060 | 93.385 / 93.302 |

| Physical cam7 take | Keys / peak bytes | First entropy ms, p50 / p95 | Last entropy ms, p50 / p95 | Host packet ms, p50 / p95 |
|---|---:|---:|---:|---:|
| Startup exposure | 5 / 27,194 | 0.22778 / 0.22779 | 15.54324 / 15.54325 | 6.920 / 10.695 |
| Short exposure | 1 / 22,297 | 0.22778 / 0.22779 | 15.54325 / 15.54325 | 6.025 / 9.774 |
| Exposure down and back | 3 / 50,142 | 0.22778 / 0.22779 | 15.54325 / 15.54325 | 6.677 / 10.383 |
| Sensor color bars and back | 3 / 77,222 | 0.22778 / 0.22779 | 15.54325 / 15.54325 | 6.652 / 10.415 |

Entropy times start at the first input word accepted by the encoder. The paired host packet interval starts at DMA completion and includes reordering the raw diagnostic pixels. The live streaming path skips that copy. The two clocks have different starting points. See the [hardware report](av2-hardware.md) for bench details.

The separate layout 2 live-notebook cadence test delivered all 1,800 pictures at 30.004 sensor fps and 0.711 Mb/s, with no missing sensor IDs or preview skips. The local HTTP client received all 1,800 AV2 packets. A second continuous AVM decode produced exactly 1,800 visible frames. Median and p95 DMA-to-packet times were 0.241 and 0.358 ms. DMA-to-Jupyter submission took 29.29 and 34.65 ms, respectively. This excludes screen presentation. The paired notebook also ran from start to finish on the saved 500-picture capture and reproduced the independent score.

Mean luma fell from 87.85 to 54.00 on the short-exposure take. It is an exposure and gain test. A separate live attempt to restore exposure mid-capture returned an I/O error after 264 pictures. It is excluded from scoring. The cause remains undetermined. A repeat with one JTAG session captured exposure changes at indices 87 and 180. The independent color-bar test switched the IMX477's own pattern generator on and off at indices 64 and 136. It retained the sensor, CSI and ISP path. The FPGA pattern source stayed disabled. Each of these four inter packets crossed 32 KiB and requested an immediate key for the next picture. The controller restored both controls and verified readback. These layout 2 tests did not include physical subject motion or independently controlled ambient low light. The archived motion and spliced cut results are separate.

## Archived AV1 captures replayed into DC-only AV2

The original 500-frame AV1 baseline is a different take from the layout 2 cam7 capture. In this comparison AV2 processes the **original** pixels. The AV2 model saves 73.8% of the bytes and loses 86.73 mean VMAF points on that chart. The motion clip saves 16.6% and loses 82.55 points.

These are **offline replays** of existing J31 IMX477 recordings. AV1 uses the archived adaptive cam6 hardware bytes. AV2 uses the restricted [fixed-point model](../codecs/av2/model/encoder.py) at qindex 80 and inter deadzone 2 with [processor headers](../boards/scu200/source/camera/imx477/host/av2_packet.py). **Verilator matched all 1,102 D2 entropy tiles** from the three full recordings and the forced cut byte for byte, including the observed key flags. The stock AVM v1.0.0 decoder matched all reconstructed visible samples. The timing and missing-ID columns describe the prior SCU200 camera captures. This replay supplies no AV2 hardware timing, frame loss, latency or throughput data.

| Input | Frames | Sensor fps / missing IDs | AV1 Mb/s | AV1 mean / p5 VMAF | AV2 Mb/s | AV2 mean / p5 VMAF | AV2 keys / peak bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| Static chart | 500 | 30.004 / 0 | 2.739 | 93.448 / 93.349 | 0.718 | 6.718 / 6.292 | 5 / 27,000 |
| Changing scene | 500 | 30.004 / 0 | 5.620 | 96.867 / 93.406 | 4.686 | 14.314 / 6.502 | 17 / 32,748 |
| Short exposure, high gain | 90 | 30.004 / 0 | 2.143 | 91.283 / 91.128 | 0.711 | 15.155 / 14.754 | 1 / 22,138 |
| Forced scene cut | 12 | Splice | 5.013 | 95.659 / 92.756 | 3.607 | 12.664 / 6.182 | 2 / 34,678 |

The high-gain run used 600 exposure lines and gain code 970. It tests a dim image with higher gain. Ambient low-light testing remains open. The changing-scene recording has substantial frame-to-frame luma changes. The forced cut joins six chart pictures to six pictures from the changing recording. The archived AV1 segment begins with a key at index 6. AV2 independently requests a key at index 7. The splice cannot establish how the AV1 refresh logic reacts to a live cut.

Rate is total native bytes × 8 × 30 divided by the frame count, in decimal Mb/s. All headers and keys count. IVF, PCIe tags and raw bytes are excluded. Original cam6 packets were decoded continuously with libdav1d. The AV2 stream was decoded continuously with stock AVM. Both use the identical ordered I420 input, 8-bit limited-range BT.709, top-left 1920 × 1080 crop, and VMAF v0.6.1. The fifth percentile uses nearest rank. Per-frame SHA-256 comparisons between model and decoder test reconstruction separately from VMAF.

### Operating points on 12-frame excerpts

Each entry shows Mb/s and mean VMAF. Every excerpt begins at an archived key. The first key makes short-clip bitrate especially sensitive to length. The changing excerpt begins at offset 266, the other single recordings at offset 0. A deadzone of D suppresses an inter-plane DC residual with absolute rounded mean difference at most D. D2 was the layout 2 hardware setting.

| Input | Adaptive AV1 | AV2 D0 | AV2 D2 | AV2 D4 |
|---|---:|---:|---:|---:|
| Chart | 3.140 / 93.347 | 2.630 / 6.617 | 1.142 / 6.518 | 1.142 / 6.518 |
| Changing | 6.180 / 98.193 | 6.549 / 17.962 | 5.501 / 17.969 | 4.889 / 17.739 |
| High gain | 2.431 / 91.263 | 2.527 / 15.160 | 1.048 / 15.143 | 1.048 / 15.143 |
| Forced cut | 5.013 / 95.659 | 4.931 / 12.810 | 3.607 / 12.664 | 4.262 / 12.476 |

Linear interpolation between the two AV2 points bracketing the AV1 rate estimates **17.965 VMAF at 6.180 Mb/s** on motion and **15.159 at 2.431 Mb/s** on high gain. The chart and cut lack a rate bracket. No DC-only AV2 point reaches the AV1 quality range. No equal-quality saving can be inferred. The [additional AV1 sweep](av2-av1-sweep.md) explores alternative model settings around the one hardware AV1 operating point. The cut also illustrates a rate increase at D4 when the smaller first inter misses the early refresh threshold and a stale anchor persists.

## Reproduce offline

From the repository root, install Python 3.11+, NumPy, OpenCV and IPython. Use the [AVM builder](../codecs/av2/tools/build-avm.sh), FFmpeg with libdav1d and a `vmaf` executable with the builtin `vmaf_v0.6.1` model. The tests use local HTTP sockets and GNU `stdbuf`.

```bash
bash codecs/av2/tools/build-avm.sh
cd boards/scu200/source/camera/imx477
python3 -B verify/test_av2_host.py -v
```

The stock decoder test exercises both layouts with simulated CPR7 completions. It uses a key with an edge inside one block, an inter picture with a square and a return to neutral. It checks AVM through the preview pipe and the paired file decode, then runs VMAF. Confirm this test passed. Python skips it when AVM or VMAF is missing.

For **layout 3**, follow the [AC replay commands](av2-quality-replay.md#reproduce). They include the archived AV1 hardware stream, model variants, stock AVM checks and a second VMAF pass that discounts enhancement gains. The [forward transform check](av2-forward.md#simulated) compares the strip RTL with the fixed-point oracle independently of packetization.

### Reproduce the archived DC-only comparison

The original private recordings are excluded from Git. Point `ARCHIVE` to the local camera build archive, then run the following from the camera directory. Each output needs a fresh path. A 500-picture replay retaining both sets of visible input and output files needs about 8 GB plus temporary scratch.

```bash
chart="$ARCHIVE/paired-live/20261215-125925-656293"
moving="$ARCHIVE/paired-live/20261215-130317-112239"
dim="$ARCHIVE/experiments-su45/exposure.dZXUEe5D/dim"
python3 -B verify/av2_replay.py build/av2-chart --scene chart --clip "$chart" 0 500 --deadzone 2
python3 -B verify/av2_replay.py build/av2-motion --scene motion --clip "$moving" 0 500 --deadzone 2
python3 -B verify/av2_replay.py build/av2-dim --scene high_gain --clip "$dim" 0 90 --deadzone 2
python3 -B verify/av2_replay.py build/av2-cut --scene cut --clip "$chart" 0 6 --clip "$moving" 266 6
python3 -B verify/av2_replay.py build/av2-chart12 --scene chart --clip "$chart" 0 12
python3 -B verify/av2_replay.py build/av2-motion12 --scene motion --clip "$moving" 266 12
python3 -B verify/av2_replay.py build/av2-dim12 --scene high_gain --clip "$dim" 0 12
```

The [replay tool](../boards/scu200/source/camera/imx477/verify/av2_replay.py) first rechecks the complete source recording, including the original sensor IDs, timestamp sequence, packet sizes, input hashes and saved live scores. It rebuilds the AV1 IVF framing at nominal 30 fps with unchanged native packets, writes the selected padded source and replays that source into the AV2 model. Each operating point retains native tiles, IVF, cropped reference, decode and per-frame scores. The summary in `results.json` includes input and output hashes. Compare normalized IVF hashes only against the same timing format.

### Separate software control

Stock AVM can retain the chart detail at much higher computational cost. This small software check shows what a less restrictive AV2 toolset can achieve on the same pixels. It does **not** estimate the hardware rate, quality or speed. All runs use the first three chart pictures in the same order, one key and two inter frames. The high share of key bytes precludes extrapolation to a long stream.

| Implementation | Mb/s | Mean VMAF |
|---|---:|---:|
| Archived adaptive AV1 hardware | 4.689 | 93.189 |
| DC-only AV2 D2 model | 2.589 | 6.393 |
| Stock AVM software Q70 | 17.773 | 95.905 |
| Stock AVM software Q90 | 6.296 | 94.340 |
| Stock AVM software Q110 | 1.712 | 91.251 |
| Stock AVM software Q130 | 0.818 | 87.336 |

[Control script](../boards/scu200/source/camera/imx477/verify/av2_control.py) uses AVM v1.0.0 software with 8-bit 4:2:0, two threads, CPU setting 9, one pass, no lookahead, partition bounds 32–64, no forward keyframes, and disabled delta-Q, TPL, CDEF, CCSO, deblocking and restoration. The minimum and maximum quantizers deliberately equal the selected Q, which causes AVM's quantizer-range warning. The script checks each actual frame type and quantizer. It retains software mode search, motion compensation, additional references and AC coefficients. The full encode sweep can take many minutes and runs only as an offline experiment.

```bash
python3 -B verify/av2_control.py "$chart" build/av2-control --qp 70 90 110 130
python3 -B verify/av2_replay.py build/av2-chart3 --scene chart --clip "$chart" 0 3 --deadzone 2
```

### Independently check RTL

From the camera directory, use Verilator and a C++17 compiler. Both encoder variants accept the same padded I420 source. Each replay needs a new RTL output directory. For **layout 3**, enable AC in the simulator and the reference check. This example uses the chart directory from the AC replay.

```bash
av2=../../../../../codecs/av2
run=build/ac-quality/chart
AV2_AC=1 bash "$av2/verify/stream.sh" "$run/reference.i420" "$run/rtl" --stalls
python3 -B "$av2/verify/sequence.py" "$run/check" --ac --source "$run/reference.i420" --rtl "$run/rtl"
```

For **layout 2**, use the DC-only comparison directory. For the three short single-recording excerpts use `--timed --stalls` in the simulation step to exercise post-ISP ingress at sensor timing. Use `--stalls` for the four longer or spliced runs.

```bash
av2=../../../../../codecs/av2
run=build/av2-chart
AV2_AC=0 bash "$av2/verify/stream.sh" "$run/reference.i420" "$run/rtl" --stalls
python3 -B "$av2/verify/sequence.py" "$run/check" --source "$run/reference.i420" --rtl "$run/rtl"
```

In the archived layout 2 simulation, all 36 sensor-timed excerpt tiles matched D2. Verilator saw no pixel stalls in those 36 pictures. At 187.5 MHz the first byte occurred after 42,188–42,205 clocks (about 0.225 ms), the last byte by cycle 2,941,603 (15.69 ms) in the testbench period of 6,249,107 cycles. The direct-input simulations drive the encoder faster than sensor cadence. Their shorter cycle counts and input backpressure belong to that stress test. None of these is a display latency measurement. The [layout 2 measurement record](../boards/scu200/source/camera/imx477/verify/av2-results.json) gives separate cycle counts and a digest of concatenated RTL tiles, each preceded by its 32-bit little-endian length.

## Live SCU200 diagnostic

Use the [cam7 SCU200 image](../boards/scu200/source/camera/imx477/ports/av2/README.md), Linux driver and J31 sensor setup from the [camera guide](../boards/scu200/source/camera/imx477/README.md). The host rejects the cam6 AV1 image. The standalone SU45P path omits the raw diagnostic tap. Open one notebook at a time with the camera directory as the working directory.

* [Live video, bitrate and VMAF](../boards/scu200/source/camera/imx477/camera-av2-live-vmaf.ipynb) displays the decoded camera feed and rolling metrics together. It needs stock AVM, OpenCV, NumPy, IPython and the VMAF CLI on Linux. Set `vmaf` on PATH or use Geto's existing camera installation. Select **Python (SCU200 Camera)** there. Run the single cell and interrupt it to stop. No raw recording is written.
* The stream notebook sends the packet as soon as its fenced DMA completion is parsed. The optional preview pipes IVF into the pinned decoder. Only the inline preview is JPEG. A local client can consume the native stream with the command below. Frame delivery over HTTP depends on the client. A late or stalled reader waits for a new key when it has fallen outside the eight-packet history.
* The paired notebook stores the two matched streams under `build/paired-av2/`, validates hashes and chronology, then decodes all pictures once for scoring. Supply the programmed PDI path in the settings cell to record its hash. This labels the supplied file and cannot independently identify the loaded hardware. The capture summary and score report include `layout`. Expect 3 for luma AC and 2 for the earlier DC-only image. The preview defaults to the lowest-scoring pair.
* A camera gap, bad status, stale reference, wrong image, malformed record or FPGA test pattern stops acceptance. The parser requires a fresh key after failure. Restart the queue before collecting another uninterrupted run. There is no inferred zero-loss result for a failed capture.
* FPGA cycle counts start on the first accepted I420 word. Host timings start after the driver returns a completed DMA request. Packet readiness, Jupyter submission and physical screen presentation are different events. These clocks cannot be added to infer end-to-end latency.

```bash
curl --silent --show-error --no-buffer http://127.0.0.1:8767/live.ivf |
  ../../../../../codecs/av2/tools/build/bin/avmdec --i420 --output-bit-depth=8 -o /dev/null -
```

For an opt-in repeat of the live notebook test on a prepared, idle cam7 device, install `nbformat` and `nbclient`. The following command owns the camera during capture and uses the local Python kernel.

```bash
python3 -B verify/av2_notebook.py build/paired-av2/live-repeat --frames 1800
```

After a paired capture, set `recording` to its directory and run the independent model regression against the saved sensor data. It selects the matching AC or DC model from `capture.json`. Legacy manifests without layout fields correspond to layout 2. This performs a fresh continuous stock decode, checks all native packet bytes against the offline encoder model, locates the first differing plane and sample, and cross-checks the scoring pass when present. It never opens the board.

```bash
python3 -B verify/av2_check_capture.py "$recording"
```

To benchmark AV1 on those **same cam7 pixels**, use the [local AV1 experiment tree](av2-av1-sweep.md#repeat-with-the-original-av1-experiment-tree). The adaptive model used here matched all 500 native packets from the archived chart. The first command checks that calibration independently. The second creates the replay the paired notebook reads. The two reference hashes, frame count, VMAF version and model must match. Re-encoding runs offline only.

```bash
python3 -B verify/av1_sweep.py "$AV1_PROJECT" "$chart/reference.i420" build/av1-check \
  --cam6 "$chart/camera-fpga-av1.ivf" --modes combined
python3 -B verify/av1_sweep.py "$AV1_PROJECT" "$recording/reference.i420" \
  "$recording/adaptive-av1" --modes combined
```

After running the scoring notebook, packet verification and AV1 replay
above on layout 3, use the following check.

```bash
python3 -B verify/av2_acceptance.py "$recording"
```

It writes `acceptance.json` with the standard score, minimum per-frame
score, count at or below 90, supplementary VMAF NEG and the same-input
AV1 comparison. It exits unsuccessfully when the mean fails to exceed
90. Passing that minimum alone does not demonstrate an advantage over AV1.
The supplementary pass uses the same visible input and decoded files.

### Low-latency live quality monitor

The [monitor](../boards/scu200/source/camera/imx477/host/av2_monitor.py)
pairs each camera reference with the stock AVM decode of the corresponding
AV2 packet. The display uses a 960 × 540 JPEG with a separate metric strip.
The scorer uses the full 1920 × 1080 I420 crop and vmaf_v0.6.1. It supplies
one adjacent reference on each side of every six-picture batch when
available, then discards the overlap scores. This preserves Motion2
across batch boundaries. Anonymous Linux memory files hold the working
images. No capture is saved to disk.

Mb/s covers the last 30 complete sensor intervals. The first timestamp
is the anchor and its packet predates the interval. The VMAF value
averages up to 30 contiguous scored pictures. Score lag counts pictures
since the most recent score. Under overload the monitor skips a display
update or a scoring batch in preference to delaying capture. A gap in
scoring resets the rolling average. The final summary reports any skips.
Camera discontinuity or decoder overrun stops the monitor.

On Geto with the [layout 3 PDI](av2-hardware.md#physical-scu200-rev-b)
and PCIe Gen3 ×4, the J31 static chart ran at **30.004 fps, 0.800 Mb/s
and 95.453 mean VMAF**. The notebook displayed and scored all 1,800
pictures. The final six scores completed during shutdown. Median and
p95 DMA completion to Jupyter submission were 24.85 and 31.33 ms.
The score trailed the picture by 9 frames at median and 11 at p95.
These intervals exclude sensor exposure and browser presentation.
A four-picture batch trial missed 36 of 450 scores, so the default is
six. See the [run counters](../boards/scu200/source/camera/imx477/verify/av2-monitor-results.json).

To validate on a saved scored take, run the following in the camera
directory. The check compares each score with the continuous offline
pass and checks every rendered bitrate and rolling average. The
500-frame chart and 240-frame color-bars transition both passed.

```bash
python3 -B verify/av2_monitor_replay.py "$recording"
```

### Diagnostic wire format

A four-byte `cam7` request returns interleaved 136-byte records and a 64-byte CPR7 footer. Each record contains a little-endian 64-bit tag, then 128 data bytes. Tag 0 carries the same camera word order as cam6. Tag 1 carries the entropy tile, with zero padding only after its last byte. A full 4 MiB slot allows 814,080 tile bytes. The [AC stream controller](av2-quality-replay.md#ac-level-check) applies a lower limit and aborts overlong tiles. The raw 3,133,440 bytes alone cost 94.0 MB/s at nominal 30 fps.

| Footer offset | Little-endian fields |
|---|---|
| 0, 8 | 64-bit sensor ID and capture tick |
| 16, 20 | 32-bit tick rate 187,500,000 and flags. Bit 0 marks a key and bit 1 a pattern. Host rejects every flag except bit 0. RTL reports aborts and errors through the completion path. |
| 24, 28 | 32-bit first and last accepted entropy byte cycle offsets |
| 32, 36, 38 | ASCII CPR7, 16-bit version 7 and size 64 |
| 40, 44 | 32-bit tile and raw lengths |
| 48, 50, 52, 54 | 16-bit width 1920, visible height 1080, coded height 1088, tile layout 3 (AC) or 2 (DC only) |
| 56, 60 | 32-bit qindex 80 and zero reserved word |

The [host parser](../boards/scu200/source/camera/imx477/host/cam7.py) uses the observed layout, key flag, inter index since key and exact tile length. It rejects unsupported layouts and midstream changes. The packetizer signals level 5.1 High for AC and 4.0 High for DC only. It never guesses the refresh period. IVF carries the `AV02` codec tag and a 30/1 presentation clock. Sensor timestamps stay in the capture manifest.
