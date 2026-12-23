# Transcodium AV1 at 800 kb/s on CertusPro-NX

[IEEE conference version](pilot/results/Transcodium-FPV800-IEEE.pdf) · [IEEE LaTeX source](pilot/paper/ieee/main.tex) · [FPGA blocks scaled by LUT4 use](pilot/results/utilization-print.pdf) · [Presentation PNG](pilot/results/utilization.png) · [Editable SVG](pilot/results/utilization.svg) · [Hierarchy manifest](pilot/results/utilization.json)

[Build both designs](pilot/reproduce/README.md) · [IP settings](pilot/ip/README.md) · [Host and driver](pilot/host/README.md)

The archive links and older experiments below refer to local bench outputs. The branch includes the latest report, executed notebook, figures and summary data.

**Latest hardware comparison** — [Two native 480p30 encoders with 784 kb/s of AV1 payload on an 800 kb/s link](pilot/README.md). The on-chip and LPDDR4 designs use eleven motion candidates, automatic cuts and a 45-picture keyframe limit. Both met the flight latency targets and missed the two reserved quality targets. [White paper](pilot/results/Transcodium-FPV800.pdf) · [LaTeX source archive](pilot/Transcodium-FPV800-LaTeX.zip) · [Functional diagram](pilot/results/functional.pdf) · [Reference memory](pilot/results/functional-memory.pdf) · [Interactive scaling](pilot/results/scaling.html) · [Executed notebook](pilot/results/CertusPro-800.executed.ipynb) · [Radar charts](pilot/results/radar.html) · [Results archive](pilot/FPV800-pilot-results.zip)

**Previous full-payload comparison** — [Nine, eleven and fifteen motion positions on two independent 480p30 encoders](improve/README.md). Eleven positions with on-chip reference storage are the first choice for the next FPV bench test. LPDDR4 matched the picture quality and recorded fewer late pictures across the full suite. The 15-position images delivered the highest VMAF. See the [decision and limitations](improve/results/decision.md), [hardware report](improve/results/report.html), [executed notebook](improve/results/CertusPro-800.executed.ipynb), [interactive radars](improve/results/radar.html), [FPGA diagrams](improve/results/architecture.pdf) and [results bundle](improve/FPV800-motion-results.zip).

**Earlier hardware comparison** — [Native 480p30 on internal EBR/LRAM and FPGA-attached LPDDR4](again/README.md). Both designs keep the previous reconstructed picture on the board. The revised transfer, bit allocation and native luma filter were tested on all 16 recordings. See the [report and recommendation](again/results/report.html), [executed notebook](again/results/CertusPro-800.executed.ipynb), [interactive radars](again/results/radar.html) and [FPGA diagrams](again/results/architecture.pdf).

The [previous pair](next/README.md) supplies the hardware baseline and the last available live camera results. See also the [original motion plan](MOTION_PLAN.md). The earlier host-memory trials below used different designs.

[Study](reports/study.html) · [Executed notebook](reports/FPV-800.executed.ipynb) · [Interactive radars](reports/radar.html) · [Frame explorer](reports/frames.html) · [FPGA block diagrams](reports/architecture.pdf) · [Results](reports/profiles.csv) · [All scenes](reports/scenes.csv) · [Camera](reports/camera.csv)

Read the [recommendation](reports/decision.md) with the [timing and utilization notes](reports/implementation.md). This experiment uses the continuous-footage edition in `~/Videos/certuspro-suite/unique`. The [input manifest](reports/manifest.csv) identifies all 16 full files. The bench uses sampled windows and a stationary chart for the live camera. The input hashes cover the full files. A score covers only the named window.

## Design and evidence

The base is local Transcodium commit `60868099b4abf2f788a03e3ea7abb7b4c8f450b6`. [A](A/README.md) is an on-chip intra-only lane with 16 blocks of buffering. [B](B/README.md) uses a reconstructed LAST picture in external host DRAM over Gen3 ×4 PCIe. Its external-memory results are specific to LPC7 and this workstation. Both designs take native I420. The host prepares each size, packs 16×16 blocks, pads borders to a 64-pixel grid and wraps tile bytes in AV1 OBUs. No FPGA spatial scaler is active. AV1 coding is in RTL. The host changes resolution before input and crops after decoding.

| Evidence group | Measurement and sample |
| --- | --- |
| control | Resident r7s8 physical control, the 20/10/5/2 Mb/s design |
| sim | Ideal-interface Verilator codec, 30 source ticks starting at frame 0, five sizes × two designs |
| alt | Verilator at 24, 20 and 15 fps with all 30 source ticks retained for scoring, 360p and 480p |
| extended | Verilator on frames 405–494 at 30 fps, 360p and 480p |
| q120, q240 | B Q120 at 360p and 480p, A Q240 at 540p, one source second each |
| key6, prefilter | Shorter key interval or a separate host luma smoothing test, B 360p and 480p |
| filters | Software receiver filters on B base simulation output |
| board | Physical file replay at native size, requested source cadence and a matched captured camera excerpt |
| board-extended | Physical three-second file replay at 360p and 480p |
| board-live | Separate camera sessions with 90 valid frames per size and design |

For each scored encode, `evidence/GROUP/DESIGN-HEIGHTpFPS/SCENE` contains `encode.json`, `stream.csv`, `stream.obu`, `scores.json` and `score.json`. Read the JSON and CSV records for hashes and units. The initial sim-A console log labels bits/s as kb/s. All tables recalculate decimal kb/s from actual AV1 bytes and are checked independently. Profiles exclude camera samples. Clip means have equal weight. Task ratios pool counts. Timing percentiles pool individual packets. A missing task denominator is undefined. The [vision method](vision/README.md) uses source detections and normalized source words as labels.

Each source tick can display only a completed picture at or before that tick. The modeled link carries 100,000 bytes per second, including OBUs. Arrival of the last byte occurs 10 microseconds per byte after the later of packet readiness or the previous arrival. An empty display gets zero VMAF and SSIM. File playback is at the requested cadence and queues service times in order. The physical file test itself submits native frames as quickly as the driver allows. These two clocks answer different questions. Camera playback uses measured timestamps and can skip stale frames before encoding. Separate omitted ticks, camera gaps, failed USB transfers, skipped captures, decoder drops and modeled late/unused pictures. Incomplete USB transfers can overlap gaps. Delay excludes camera exposure, RF framing, retry, receiver decode, display and scanout.

## Reproduce with the existing local installation

Use the matching source tree and tool images. Local drivers, licensed IP, raw media and build trees stay on the bench. The [A](A/README.md), [B](B/README.md) and [review](review/README.md) instructions cover exact build commands, requester regressions, board constraints and reports. Use fresh output directories for new implementations and experiments. Encoders and scorers reuse completed records in an existing directory. The 30-frame camera input is taken from the initial control's consecutive captures 40–69.

```bash
cd "$HOME/Transcodium-CertusPro-AV1/fpv800"
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
python3 "$HOME/.codex/skills/certuspro-vmaf/scripts/verify.py" "$HOME/Videos/certuspro-suite/unique"
"$PY" -B sweep.py prep
"$PY" -B sweep.py A
"$PY" -B sweep.py B
bash alt.sh
"$PY" -B extended.py
"$PY" -B sweep.py B --heights 360 480 --group q120 --q 120
"$PY" -B sweep.py B --heights 360 480 --group key6 --period 6
"$PY" -B prefilter.py
# Rebuild the separate Q240 simulation as documented in A/README.md.
for group in sim alt extended q120 q240 key6 prefilter; do
  "$PY" -B score.py --group "$group" -j 4
done
"$PY" -B native.py
"$PY" -B path_model.py
for h in 360 480; do
  HEIGHT="$h" "$PY" -B enhance.py $(seq -w 1 16) cam
done
"$PY" -B loss.py
"$PY" -B gallery.py sim
```

The offline fixtures `review/cli_test.py` and `review/protocol_test.py` exercise the bench without a device. The actual board procedure in `session.sh` is specific to the idle LFCPNX-100, the stock LPC7 module, the archived resident image and the USB topology of Geto. It requires exclusive access. The arguments are architecture, route directory, corresponding map directory and reviewed bitstream SHA-256. The measured options are `--extended` for A and `--wide --extended` for unified B. The script changes volatile SRAM, temporarily unloads the driver and re-enumerates PCIe. It checks for successful restoration using the local loader receipt. No flash operation is requested. Running the analysis notebook never calls this script.

```bash
for group in board board-live board-extended; do
  "$PY" -B score.py --group "$group" -j 3
done
python3 -B review/protocol.py sim alt extended board board-extended board-live
python3 -B review/protocol.py q120 q240 key6
python3 -B review/protocol.py prefilter
"$PY" -B review/last.py board board-live board-extended --expect 224 -j 3
"$PY" -B gallery.py board
"$PY" -B totals.py
"$PY" -B assemble.py
python3 -B charts.py
python3 -B traces.py
python3 -B review/budget.py
"$PY" -B notebook.py
```

The diagram command is `python3 -B diagrams.py OUTPUT_DIR` with a fresh output directory. The image sources and hierarchy counts are in [architecture.json](reports/architecture.json). The offline notebook consumes the report files and authored observations. Update those observations if inputs or results change. The camera monitor is a [separate executed notebook](reports/input-monitor.ipynb) that accesses the physical source only when run. Its preview rate describes kernel submissions.

All local camera frames and test copies remain within this workspace.

After exporting the final notebook, run `"$PY" -B check_study.py` and `python3 -B archive.py` for the completed dataset. The archive contains experiment source, viewing copies, reports, scored traces and load receipts. It excludes raw camera buffers, licensed build directories, FPGA bitstreams and raw OBUs. The reduced archive supports notebook analysis. Re-decoding, hardware validation and source re-encoding use the bench evidence tree.

## Controlled B follow-up

I repeated the two leading profiles after the main comparison with scoring paused. This uses 32 more replays and six additional live camera trials. See [isolated replays](reports/confirm-profiles.csv) and [camera pairs](reports/confirm-live.csv). The separate board invocation uses the same B seed 5 route, map and SHA with `--wide --group confirm --confirm`. Build the optional AVX2 host code first with `B/build_camera.sh` on this host. The kernel is restricted to 1920×1080 I420 input and 854×480 output. Full-resolution capture and encoder references are unchanged.

```bash
"$PY" -B confirm.py
"$PY" -B review/last.py confirm confirm-live1 confirm-live2 confirm-live3 confirm-live4 confirm-live5 confirm-live6 --expect 38 -j 2
```

In the combined report, 1,005 streams belong to the initial cohorts and 38 to this follow-up. The follow-up is reported separately to preserve the distinction between the original matrix and the controlled rerun.
