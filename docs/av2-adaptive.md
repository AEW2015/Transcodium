# AV2 adaptive entropy on the IMX477

[Open the replay notebook](../boards/scu200/source/camera/imx477/camera-av2-adaptive-review.ipynb) · [Live AV1 and AV2](../boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb) · [Per-frame measurements](../boards/scu200/source/camera/imx477/ports/dual/adaptive/frames.csv) · [Replay checks](../boards/scu200/source/camera/imx477/ports/dual/adaptive/replay.json)

**The adaptive prototype saved 42.5% of the bytes on four hand sweeps
without changing a single decoded pixel.** The largest one-second burst
fell by 41.5%. All 1,800 frames exceeded 90 on VMAF v0.6.1.
The benchmark compares AV2 with the [detail profile](av2-detail.md).
Both profiles use the same camera input for every comparison.

The adaptive numbers below come from **RTL simulation**, **host replay**
and **Vivado 2026.2 routing**. The board remains on the physically tested
detail image. The adaptive cam8 image and standalone SU45P image are
opt-in builds. No adaptive hardware capture or real-world frame-drop
measurement has been made.

## Hand motion

Rates include each native AV2 packet header and startup key at nominal
30 fps. They exclude IVF, PCIe and transport overhead. Each peak uses
30 consecutive frames within the same take. Quality uses all visible
1920 × 1080 I420 samples from the stock decoder paired with the original
ISP output. All four sweeps were used in development.

| Take | Frames | Mean Mb/s, detail → adaptive | Peak Mb/s, detail → adaptive | Largest packet in bytes, detail → adaptive | VMAF mean / min, both |
|---|---:|---:|---:|---:|---:|
| First | 500 | 3.849 → 2.215 | 5.326 → 3.142 | 65,186 → 48,903 | 96.493 / 90.476 |
| Second | 500 | 4.127 → 2.383 | 5.464 → 3.281 | 64,909 → 48,679 | 95.754 / 90.091 |
| Third | 500 | 3.471 → 1.997 | 5.447 → 3.230 | 64,819 → 48,619 | 95.824 / 90.173 |
| Fourth | 300 | 3.377 → 1.918 | 5.614 → 3.184 | 65,001 → 48,770 | 95.799 / 90.198 |
| **All** | **1,800** | **3.743 → 2.152** | **5.614 → 3.281** | **65,186 → 48,903** | **95.986 / 90.091** |

Total native bytes fell from 28,069,868 to 16,137,311. All 1,684 rolling
windows got smaller. Keyframe bytes fell 28.4% and inter-frame bytes fell
46.6%, accounting for most of the saving. The window at indices 149–178 in the fourth take
fell from 5.614 to 3.171 Mb/s. The new highest window is in the second
take. Motion still raises bitrate, and there is no hard cap.

Stock AVM v1.0.0 matched the two visible reconstructions by SHA-256.
All 131 keys stayed at the same indices. All paired scores matched
frame by frame. Because the pixels are identical, the earlier
[detail VMAF NEG results](../boards/scu200/source/camera/imx477/ports/dual/detail/motion-neg.json)
also apply. That stricter check averaged 92.318 and had 1,424 frames
above 90. It was not rerun. Neither quality metric supplies a lower
bound for arbitrary content.

**AV1 context.** On the first sweep the archived FPGA AV1 stream
used 5.620 Mb/s at 96.867 VMAF. Adaptive AV2 used 2.215 Mb/s at
96.493 VMAF. The [earlier uniform-cutoff AV1 model interpolation](av2-detail.md#hand-motion-replay)
estimated 5.261 Mb/s at 96.493. Relative to that one-take estimate
the saving is about 57.9%. The measured AV1 encoder and interpolated
AV1 model operate at different settings.

## Static scenes, gain and transitions

Across all 12 camera takes, every one of the 3,940 native packets was
smaller. The decoded pixels, frame scores and refresh indices matched
detail on each take. All 3,592 complete 30-frame windows shrank.

The first set of 1,070 saved inputs covering the chart, short exposure,
color bars and exposure changes went from 0.207 to 0.131 Mb/s overall.
Mean VMAF was 94.822 on both profiles, with a minimum of 91.855.

A second set of 1,070 frames has [simultaneous physical AV1 and detail
AV2 packets](../boards/scu200/source/camera/imx477/ports/dual/detail/hardware.json).
We replayed that exact raw tap through adaptive RTL. Each row below
uses this second set. Short exposure with high gain is a low-light proxy.

| J31 input | Frames | AV1 FPGA Mb/s | Detail FPGA Mb/s | Adaptive RTL Mb/s | Adaptive peak Mb/s | AV1 VMAF | Both AV2 VMAF mean / min |
|---|---:|---:|---:|---:|---:|---:|---:|
| Chart | 500 | 2.715 | 0.191 | 0.122 | 0.396 | 93.330 | 95.158 / 94.709 |
| High gain | 90 | 2.161 | 0.166 | 0.099 | 0.288 | 91.293 | 92.001 / 91.684 |
| Color bars and return | 240 | 1.995 | 0.177 | 0.106 | 0.396 | 93.341 | 95.216 / 94.772 |
| Exposure step and return | 240 | 2.547 | 0.214 | 0.138 | 0.396 | 92.493 | 93.882 / 91.839 |

AV2 scored above 90 on every frame of these recordings with the standard
model. The [earlier VMAF NEG evaluation](av2-detail.md#paired-raw-comparison)
favored AV1 across these four scenes. Results apply to these camera
settings and this restricted codec.

## What changed in the FPGA

The [literature review](av2-review.md) and [AV2 profile notes](av2-spec.md)
describe the starting point. This experiment applies the probability
update procedure from [AV2 v1.0.0 §8.2](https://av2.aomedia.org/v1.0.0/index.html).
The [table generator](../codecs/av2/verify/gen_adaptive.py) extracts rates
from the pinned [AVM v1.0.0 source](https://github.com/AOMediaCodec/avm/tree/v1.0.0).
Equal initial probabilities in different contexts still need separate
histories.

* **Learn the symbol distribution inside each tile.** Each coded symbol
  uses its current cumulative distribution function (CDF). The FPGA
  updates up to seven 15-bit boundaries in parallel on each accepted
  nonliteral symbol. The count saturates at 32 and the update rate
  changes after 16 and 32 observations. Literal bits bypass the table.
  Handshake stalls cannot apply an update twice.
* **Keep state on chip.** The [CDF bank](../codecs/av2/rtl/av2_adaptive.sv)
  uses a 128 × 111-bit distributed RAM and a validity bitmap. Context
  IDs span 0–118. Keys and inters select different initial tables.
  Tile start and abort clear the validity state. No frame history of
  probabilities, external encoder RAM or LPDDR5 is required.
* **Preserve the quality decisions.** A second arithmetic range calculation
  tracks only the normalized width with the old, fixed probabilities.
  Counting the normalization shifts and stop bit reproduces the old tile
  cost. It generates no second bitstream. This cost feeds the rolling
  history, refresh and light-key decisions. Actual adaptive bytes drive
  transport limits. The existing skip allowance still applies to inter
  decisions. The fixed cost saturates at 524,287 bytes. Identical decisions
  assume both encoders complete successfully.
* **Keep the stream decodable.** Prediction, transforms, reference storage,
  Q80 keys, Q128 inters and key scheduling remain as in detail. The FPGA
  emits the compressed tile. The host signals `disable_cdf_update=0` and
  supplies framing and lengths. The CPR8 footer identifies adaptive as
  `0x80380750`. The standalone packetizer must call
  `packet(tile, index, ac=True, motion=True, adaptive=True)`.
  The [live notebook](../boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb)
  reads the profile automatically. Restart its kernel after upgrading
  the host modules. An **AV2 detail** label indicates the previous image.

## FPGA implementation

Both routes targeted a 187.5 MHz codec clock. The [24 shared input
files](../boards/scu200/source/camera/imx477/ports/dual/adaptive/shared.json)
matched by hash. Only the SCU200 diagnostic build includes the raw tap,
PCIe and AV1. The standalone build includes the camera and byte interface.

| Routed design | LUTs | FFs | BRAM36 | DSPs | Setup / hold slack in ns |
|---|---:|---:|---:|---:|---:|
| SCU200 dual detail | 27,605 | 31,772 | 167.5 | 131 | +0.421 / +0.010 |
| [SCU200 dual adaptive](../boards/scu200/source/camera/imx477/ports/dual/adaptive/scu200/resources.json) | 29,237 | 32,460 | 167.5 / 192 | 133 | +0.430 / +0.010 |
| SU45P detail | 9,116 | 9,331 | 64 | 50 | +1.130 / +0.012 |
| [SU45P adaptive](../boards/scu200/source/camera/imx477/ports/dual/adaptive/su45/resources.json) | 10,721 | 10,019 | 64 / 72 | 52 | +1.230 / +0.010 |

The standalone prototype uses 44.7% of LUTs, 20.9% of registers, 88.9%
of BRAM and 54.2% of DSPs. Incremental use is 1,605 LUTs, 688 registers,
zero BRAM and two DSPs. The CDF update hierarchy used 1,516 LUTs. The
old-cost calculation used 196 LUTs and both extra DSPs. Hierarchical
counts include logic redistributed during optimization.

Both designs had zero routing errors, unclocked register pins and
unconstrained internal endpoints. The SU45P launcher was interrupted
after IP generation during a script edit. Routing resumed from the
verified IP project. Fresh staging matched all 35 SU45P inputs and 63
initial SCU200 inputs byte for byte. Both complete source and image
manifests passed checksum verification.

**Remaining timing review.** The slack applies to constrained paths.
Vivado flagged 40 SCU200 TIMING-16 warnings. [Direct checkpoint queries](../boards/scu200/source/camera/imx477/ports/dual/adaptive/scu200/pci-slack.txt)
for every named PCIe CORECLK to user_clk endpoint found worst setup
+2.737 ns and hold +2.216 ns. SCU200 retains 182 CDC-15, one TIMING-9
and 15 TIMING-18 warnings. SU45P retains 40 CDC-15 and 14 TIMING-18
warnings. Camera controls, D-PHY, reset timing and clock-domain crossings
need board and IP review. No new timing exceptions or waivers were used.
The 14 SU45P stream outputs passed min/max checks against the assumed
±0.60 ns receiver budget.

## Simulation and host measurements

The [first recorded key and two inter frames](../boards/scu200/source/camera/imx477/ports/dual/adaptive/verified.json)
produced native packets of 48,903, 30 and 20 bytes. Detail produced
65,186, 155 and 145. The first adaptive tile byte arrived at cycle
42,479, about 0.227 ms after the first input. The [public three-frame
regression](../boards/scu200/source/camera/imx477/ports/dual/adaptive/public-key.json)
uses different pictures and produced 132, 526 and 20 bytes. Both
sequences decoded identically to the independent reconstruction model.

For each camera take, Verilator simulated one continuous stream through
the post-ISP camera ingress with output stalls and the IMX477 line
schedule. AVM decoded the resulting IVF, including every refresh.
The checker compared all RTL tile bytes and flags to the model before
matching the stock decoded sample hash. Simulated sensor timing uses
a shortest period of 6,249,107 cycles. No camera input pixel stalls or
aborts occurred across 3,940 pictures. Maximum input FIFO occupancy was
one word. On the four hand sweeps, median time to first byte was
0.227 ms for keys and 0.226 ms for inters. An empty region may delay
the first byte to 0.977 ms. The latest last byte on these four takes
arrived at cycle 3,002,524 (16.013 ms). Diagnostic DMA records complete
later. These are clock-cycle measurements, independent of simulator
wall time.

* The [simultaneous cam8 replay](../boards/scu200/source/camera/imx477/ports/dual/adaptive/dual-timed.txt)
  matched the raw bytes and both coded streams on the first five hand
  frames. The peak queue depth was two words. [Eight public cam8 vectors](../boards/scu200/source/camera/imx477/ports/dual/adaptive/dual-sim.json)
  passed the packet and reconstruction checks. On those stripes AV2
  actually used 21.8% more bytes than AV1 for equal scores.
* Two randomized Icarus runs per probability bank exercised 12,331 and
  12,833 tokens, respectively, including repeated contexts, output
  stalls, resets and the parallel length counter. The 14-frame pressure
  and exposure regression triggered keys at 0, 5, 6 and 8. The recovery
  test interrupted a pressured key. All 13 accepted frames matched AVM
  including the restart.
* **Failure case.** The [synthetic stress clip](av2-motion-inputs.md)
  filled the 1,024-word standalone ingress at cycle 1,159,958 of frame
  zero. The 32,768-word dual queue filled at line 598 of that frame.
  Allowing the planar input to pause let all 96 frames decode. Rate
  dropped from 15.276 to 9.577 Mb/s with identical 55.725 mean VMAF.
  This scene fails the camera throughput and quality objectives.

### Host replay at 30 fps

[Stock AVM plus visible-frame hashing](../boards/scu200/source/camera/imx477/ports/dual/adaptive/hostspeed.json)
processed the four hand recordings at 36.59 fps combined during concurrent
build and replay work. The slowest take ran at 33.72 fps. These unpaced
runs include reading decoded I420 through a pipe and hashing it in Python.

For the dual monitor we paced the first hand sweep at 30 Hz with
synthetic IDs and timestamps using the original cam6 FPGA AV1 stream
and the byte-checked adaptive RTL stream. Both runs rendered all 500
preview pairs. Every sampled VMAF matched its full offline trace.

| Host run | Preview pairs | Scored pairs | Median / p95 score lag, frames | Median / p95 delivery to JPEG, ms |
|---|---:|---:|---:|---:|
| [During build and simulations](../boards/scu200/source/camera/imx477/ports/dual/adaptive/host-dual.json) | 500 | 218 | 19 / 29 | 38.51 / 122.53 |
| [After routing](../boards/scu200/source/camera/imx477/ports/dual/adaptive/paced-dual.json) | 500 | 254 | 16 / 22 | 27.98 / 42.63 |

The second run delivered 30.003 pairs/s and finished in 17.107 s
including final score processing. The monitor samples VMAF to keep the
video current. Preview timing excludes exposure, FPGA processing,
DMA, notebook transport and display. All quality tables earlier on
this page use full offline scores.

## Reproduction

Start at the repository root with the [AVM and VMAF tools](av2-spec.md#source-pins-and-reproduction)
and the [build prerequisites and fixed AV1 assets](../boards/scu200/source/camera/imx477/ports/dual/README.md#build-and-program).
Use Python 3.11 or newer, NumPy, Icarus, Verilator and the camera host
environment. The optional video export uses OpenCV and FFmpeg with
libx264. Keep the working directory on a shared volume if the tools
run in separate environments.

```bash
set -euo pipefail
av="$PWD/codecs/av2"
camera="$PWD/boards/scu200/source/camera/imx477"
mkdir -p "$camera/build"
work=$(mktemp -d "$camera/build/adaptive.XXXXXXXX")
python3 -B "$av/verify/gen_adaptive.py" --rates | cmp - "$av/model/av2_rates.py"
python3 -B "$av/verify/gen_adaptive.py" | cmp - "$av/rtl/av2_adaptive_tables.sv"
python3 -B "$av/verify/test_adaptive_model.py"
python3 -B "$av/verify/test_adaptive_rtl.py"
python3 -B "$av/verify/sequence.py" "$work/key" --adaptive
AV2_ADAPTIVE=1 AV2_SIMULATOR="$work/sim" bash "$av/verify/stream.sh" \
    "$work/key/three.i420" "$work/rtl" --timed --stalls --skip-idle
python3 -B "$av/verify/sequence.py" "$work/key" --adaptive \
    --source "$work/key/three.i420" --rtl "$work/rtl"
python3 -B "$av/verify/test_detail_sequence.py" --adaptive --simulator "$work/sim"
python3 -B "$av/verify/test_burst_recovery.py" --adaptive --simulator "$work/sim"
```

The private recordings stay local. For a pinned [hand recording](av2-motion-inputs.md),
set `raw` to its padded I420 path. Each picture is 3,133,440 bytes.
Use `first`, `second`, `third` or `cam3` for the corresponding take.
For a new camera input, the model and RTL checks still work. Archive
comparisons require a matching reference digest.

```bash
take=first
dir="$work/$take"
python3 -B "$camera/verify/motion_replay.py" "$raw" "$dir" --scene "$take" --adaptive
"$work/sim" "$raw" "$dir/timed" --timed --stalls --skip-idle
python3 -B "$av/verify/replay_tiles.py" "$work/sim" "$dir/adaptive" "$dir/timed" \
    --existing --timed --hash-only
python3 -B "$camera/verify/compare_prototype.py" --take "$take" \
    --candidate "$dir/adaptive" --output "$dir/checked"
python3 -B "$camera/verify/adaptive_report.py" "$work/report" "$dir"
python3 -B "$camera/verify/adaptive_preview.py" "$dir/checked" \
    "$dir/timed/stream.ivf" "$work/$take.mp4"
```

Pass multiple take directories to `adaptive_report.py` to combine their
results. The additional recordings use names `chart`, `dim`, `bars` and
`switch`. Prefix each with `j31-` for the detail hardware set. The
synthetic case uses separate `detail`, `planar` and `overflow` directories.
To replay the viewer, set `av1` to the first sweep's original AV01 IVF.

```bash
python3 -B "$camera/verify/adaptive_viewer.py" "$work/first" "$av1" \
    --example "$camera/build/adaptive-dual-replay.jpg"
```

To supply the local notebook video, export the four matched previews
above and concatenate them in playback order. The compressed preview
is excluded from bitrate and VMAF calculations.

```bash
printf "file '%s.mp4'\\n" cam3 first second third >"$work/movies.txt"
ffmpeg -nostdin -n -f concat -safe 0 -i "$work/movies.txt" -c copy \
    -movflags +faststart "$camera/build/adaptive-replay.mp4"
```

Build both targets with Vivado 2026.2. Set `SCU200_AV1_FIXED_ASSETS`
as described in the dual-camera README. Neither route programs hardware.

```bash
cd "$camera"
bash ports/av2/build.sh adaptive45 route | tee "$work/small.log"
bash ports/av2/build.sh adaptive route | tee "$work/dual.log"
small=$(awk '/^AV2_BUILD_PASS /{print $2}' "$work/small.log")
stage=$(awk '/^AV2_BUILD_PASS /{print $2}' "$work/dual.log")
python3 -B ports/av2/check.py "$small" --paired "$stage"
(cd "$small" && sha256sum --quiet -c source.sha256 image.sha256)
(cd "$stage" && sha256sum --quiet -c source.sha256 image.sha256)
codec="$stage/work/vivado-prores.stream/codec"
vivado -mode batch -source ports/av2/check_bar.tcl -tclargs \
    "$codec/project/endpoints.runs/impl_1/xilinx_pcie4_uscale_ep_routed.dcp" \
    "$codec/methodology.rpt"
```

Use the [cam8 programming and capture instructions](../boards/scu200/source/camera/imx477/ports/dual/README.md#build-and-program)
for a physical trial. The expected profile is `adaptive`. The [SCU200
manifest](../boards/scu200/source/camera/imx477/ports/dual/adaptive/scu200/image.sha256)
and [SU45P manifest](../boards/scu200/source/camera/imx477/ports/dual/adaptive/su45/image.sha256)
identify the two prototype builds.
