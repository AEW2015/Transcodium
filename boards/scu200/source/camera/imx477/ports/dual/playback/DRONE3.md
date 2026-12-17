# SCU200 full-flight replay with AV1 Event and AV2 Pilot

[AV1 and AV2 Pilot and Event settings and tests](profiles/README.md) · [Capture and review notebook](../../../camera-drone-lpddr.ipynb) · [Source clips and licenses](hw/media/README.md) · [Previous hardware results](DRONE2.md) · [Frame-level CSV exporter](hw/frame_metrics.py) · [AV2 Pilot quantization and latency study](profiles/pilot/README.md)

## Hardware results on 17 December 2026

[Implementation and remaining warnings](hw/DRONE3-ROUTED.md) · [Comparison CSV](hw/drone3-hardware.csv) · [Native stream and reference hashes](hw/drone3-streams.json) · [Coast repeat](hw/drone3-coast-timing.json) · [AV2 packet breakdown](hw/drone3-packet-changes.csv)

All four complete clips passed through the physical SCU200. Both encoders returned all 8,703 pictures in sequence. The recorder found zero dropped frames and zero pixel mismatches. The normalized runs span 290.1 seconds of video per codec. Each frame matched the reference used for Drone 2. All 8,703 AV1 packets were unchanged.

The first pass averaged 29.993 fps. One coastal interval before zero-based frame 973 lasted 100.264 ms, with a 120.032 ms host turnaround on the preceding pair. Its AV1 and AV2 last-byte times were 16.25 and 15.92 ms. The cause of the gap is unresolved. The complete 3,098-frame repeat ran at exactly 30 fps with zero late starts and both IVF files were byte-identical. The tables retain the first pass and exclude the repeat and startup checks.

| Flight | Frames | FPGA fps | AV1 Mb/s | AV1 peak | AV1 VMAF | AV2 Mb/s | AV2 peak | AV2 VMAF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| FPV freestyle | 1,271 | 30.000 | 11.67 | 20.95 | 86.12 | 8.69 | 19.15 | 78.10 |
| Calvillo | 1,234 | 30.000 | 19.23 | 21.36 | 80.31 | 11.66 | 13.16 | 71.93 |
| Washington coast | 3,098 | 29.981 | 8.90 | 14.34 | 87.06 | 5.41 | 10.30 | 80.50 |
| Rockies | 3,100 | 30.000 | 21.52 | 35.38 | 85.50 | 18.35 | 30.70 | 78.27 |
| All flights | 8,703 | 29.993 | 15.27 | 35.38 | 85.41 | 11.38 | 30.70 | 78.14 |

### What changed on AV2

Relative to Drone 2, Pilot reduced the average from 12.22 to 11.38 Mb/s (6.88%) and the busiest second from 32.88 to 30.70 Mb/s (6.62%). Mean VMAF fell from 82.89 to 78.14. Only 708 of 8,703 AV2 frames (8.14%) exceeded 90. No complete flight met the mean VMAF goal on either stream.

| Flight | Change in average rate | Change in one-second peak | Change in VMAF | Drone 2 keys | Pilot keys |
|---|---:|---:|---:|---:|---:|
| FPV freestyle | +0.87% | +6.73% | -4.46 | 825 | 604 |
| Calvillo | -26.45% | -27.94% | -4.81 | 1,234 | 617 |
| Washington coast | -8.73% | -9.55% | -4.17 | 1,300 | 1,159 |
| Rockies | -1.10% | -6.62% | -5.44 | 2,901 | 2,028 |
| All flights | -6.88% | -6.62% | -4.76 | 6,260 | 4,408 |

FPV freestyle regressed on both rate and quality. In the busiest Pilot second (frames 748–777), Drone 2 used 30 keys. Pilot used 15 keys and 15 inter pictures. At the 15 positions that changed to inter, packet bytes grew from 1,121,006 to 1,360,423. That added 1.915 Mb/s during the same second, outweighing 0.707 Mb/s saved on the other 15 positions. The two builds peak one frame apart. The packet breakdown groups observations by the two frame types, with K for key and P for inter. It includes changes in quantization and prediction history, so it cannot isolate the effect of frame type alone.

Keep Drone 2 as the quality baseline for freestyle. A useful next experiment is to estimate inter residual cost before committing to inter on fast motion. Calvillo illustrates the other side of this choice. Switching half the pictures to inter helped cut the average bitrate by 26.45%, with a loss of 4.81 VMAF points.

### Timing on the first pass

| Interval in ms | Minimum | Median | P95 | Maximum |
|---|---:|---:|---:|---:|
| AV1 first byte | 0.228 | 0.229 | 0.459 | 0.459 |
| AV1 last byte | 15.903 | 16.348 | 21.148 | 28.991 |
| AV2 first byte | 0.228 | 0.229 | 0.980 | 0.980 |
| AV2 last byte | 15.770 | 16.062 | 20.596 | 28.274 |
| Host submission to paired result | 38.656 | 58.354 | 62.785 | 120.032 |

## What runs on the board

The host normalizes each full clip to 1920 × 1080 at 30 fps and submits 4,147,200 bytes of packed YUYV per picture. The SCU200 writes the picture to LPDDR5 and reads it back before feeding the same planar samples to both encoders. Two input slots and two diagnostic result slots occupy 16 MiB. The host stays connected and refills the slots throughout each flight. The [transport](hw/transport/README.md) checks each completion. Prediction storage stays on chip.

The [image staging script](hw/vivado/stage.py) fixes the two requests to `2'b01`. Bit 0 selects Event for AV1, bit 1 selects Pilot for AV2. The [independent profile simulation](profiles/final/README.md) exercises the corresponding controls. This image has a fixed assignment throughout playback. The host checks CPR8 identifier `0x80380a80` on every frame. The CSV labels follow that identifier. Live profile changes remain a simulation feature.

| Encoded stream | Role | Configuration |
|---|---|---|
| AV1 Event | Local recording | Q80, 112 KiB anchor, luma cutoffs 68, 134 and 300 |
| AV2 Pilot | Flight feed | Q128, 96 KiB exception store, reduced high-frequency detail, inter cutoff 3 |

This compares two different coding policies. Compare each codec against its own [Drone 2](DRONE2.md) stream to assess the effect of the changes.

## Reading the measurements

- The FPGA period is 6,250,000 cycles at 187.5 MHz. An interval above that threshold is a late start. Missing frame IDs, changed pixels or failed completions invalidate a capture.
- Rates include native packet headers and exclude IVF framing and diagnostic DMA. Peak rate is the largest sum over 30 consecutive packets within a single flight. Overall means are frame weighted.
- The recorder verifies the full padded raw return. After capture, libdav1d and AVM 1.0.0 decode the archived streams continuously. The scorer checks each reference hash before measuring VMAF v0.6.1 on the visible 1920 × 1080 pixels. A score above 90 means strictly greater than 90.
- FPGA timing runs from the first accepted planar word to the first or last entropy byte. The host interval covers submission through receipt of the paired DMA result, including queueing. These intervals overlap. Camera exposure, radio transport, decoding and display are outside both measurements.
- The paired MP4 files are downscaled H.264 viewing copies of the verified decodes. Their overlays use the original native coded rates and the full-resolution scores.

## Reproduction

Start in `boards/scu200/source/camera/imx477` with the [camera environment and prepared input windows](README.md). Complete the [Drone 2 simulation setup](DRONE2.md#reproduction) through `compare30`. Keep the full Git history for the pinned RTL. Use fresh output directories. The notebook defaults to reviewing the four scored flights under `build/ddr-playback/hardware-v3/flights`.

```bash
set -euo pipefail
P=ports/dual/playback
D="$PWD/build/ddr-playback"
W="$D/run-drone2"
O="$D/hardware-v3"
F="$O/independent"
B="$O/board"
export SCU200_AV1_FIXED_ASSETS="$PWD/build/dual-assets"
mkdir -p "$O"
bash "$P/profiles/final/stage.sh" "$W/tune" "$F"
(cd "$F" && bash compile.sh)
CAM8_AV1_MODES=E CAM8_AV2_MODES=P python3 -B "$P/drone2_bench.py" "$W/tune" "$F" "$O/controls" \
    --frames 30 --jobs 2 --inputs "$D/benchmark/inputs" --reuse-baseline "$W/compare30/candidate" \
    --windows town coast-slow coast-fast rockies-fast rockies-slow
python3 -B "$P/hw/vivado/stage.py" "$F/probe" "$B" --event-pilot
cmp "$B/source.sha256" "$P/hw/vivado/drone3.sha256"
(cd "$B" && sha256sum --quiet -c source.sha256)
bash "$P/hw/tests/build.sh" "$B" "$O/adapter"
"$O/adapter/test-yuy8" "$D/benchmark/inputs/town/playback.yuyv" \
    "$O/adapter/sample.bin" 30 > "$O/adapter/sizes.txt"
python3 -B "$P/hw/tests/check.py" "$O/adapter" "$O/controls/candidate/town" \
    --event-pilot --reference "$D/benchmark/inputs/town/reference.i420"
(cd "$B" && bash vivado/build.sh route 2)
python3 -B ../../vivado/check_routed_reports.py "$B/route/codec"
(cd "$B/route/codec" && sha256sum -c codec_shell.sha256)
```

Review the routed reports and follow the [SCU200 startup procedure](hw/ROUTED.md#board-startup) to load the verified image via volatile JTAG and bind the queue driver. Confirm the endpoint and the idle board before switching images. The comparison command below also needs the scored Drone 2 archive.

```bash
tag=0x80380a80
img="$B/route/codec/codec_shell.pdi"
python3 -B "$P/hw/record.py" coast "$O/smoke" --frames 3 --expect-profile "$tag" --image "$img"
python3 -B "$P/hw/tests/match.py" "$O/matches" --candidate "$O/controls/candidate" --event-pilot --study "$D"
for clip in freestyle calvillo coast rockies; do
    python3 -B "$P/hw/record.py" "$clip" "$O/flights/$clip" --expect-profile "$tag" --image "$img"
done
for clip in freestyle calvillo coast rockies; do
    python3 -B "$P/hw/score.py" "$O/flights/$clip"
    python3 -B "$P/hw/preview.py" "$O/flights/$clip" --expect-profile "$tag"
done
python3 -B "$P/hw/compare.py" "$D/hardware-v2/flights" "$O/flights" "$O/comparison.csv" \
    --baseline-profile 0x80380980 --candidate-profile "$tag"
python3 -B "$P/hw/summarize.py" "$O/flights" "$O/summary.csv"
python3 -B "$P/hw/frame_metrics.py" "$O/flights" "$O/frames.csv" --expect-profile "$tag" --require-scores
python3 -B "$P/hw/watch.py" "$O/flights" "$O/review.html" --clips freestyle coast rockies calvillo --expect-profile "$tag"
```
