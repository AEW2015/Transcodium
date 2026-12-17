# Final example • AV1 Event and AV2 Pilot

The [saved assignment](assignment.json) uses AV1 Event for a local recording and AV2 Pilot for a flight feed. Both cores consume each accepted planar word together. This example has its own simulation stage. The [single-switch experiment](../README.md) still works independently.

| Role | Signal | Encoding choices |
|---|---|---|
| Local recording | AV1 Event | Q80, 112 KiB anchor, luma cutoffs 68, 134 and 300 |
| Flight video | AV2 Pilot | Q128, 96 KiB exception store, no boost above position 5, prune unit levels after position 10, inter cutoff 3 |

The only input is the 30-picture Calvillo excerpt, source frames 90 through 119 inclusive on the normalized 30 Hz timeline. The preview stretches one second to ten seconds so the per-frame information is readable. It uses scaled outputs decoded by libdav1d and AVM v1.0.0. The native IVF streams preserve the original frame rate. These results come from cycle simulation. The [full hardware replay](../../DRONE3.md) uses the same fixed assignment on the SCU200 with LPDDR5 playback.

## What is recorded

Each worker has a separate control input. Its synchronized value is committed on the first accepted planar word. The bench reads both actual worker inputs after that clock edge and asserts they hold through the end of the frame. It writes one observed pair of modes to the log after each commit. In a two-letter log entry the first letter denotes AV1 and the second AV2. E means Event and P means Pilot. The format is independent of the existing numeric CPR8 configuration ID.

[Frame log](frames.csv) · [Verification record](verification.json)

The frame log has one row per input pair. Frame is one-based within the excerpt. Source index is zero-based within the original normalized clip. PTS is relative to the excerpt start. The fields include both requested profiles, both applied profiles, key/inter decisions, native packet sizes, VMAF v0.6.1 and hashes. Timings run from simulated playback issue to the last entropy byte of each stream or to pair completion. They exclude physical PCIe, host, radio, display and camera delays. Coded rate includes codec headers and excludes IVF framing and the H.264 comparison preview.

## Independent controls on slow coast

Each regression uses six paired pictures from the same reset point. The alternate schedule starts with Pilot and changes on each subsequent picture. These are Verilator results.

| Mode pairing | Frame log | Packet and decoded hashes |
|---|---|---|
| AV1 Pilot and AV2 Event | [Applied profiles](regression/P-E/frames.csv) | [Verification](regression/P-E/verification.json) |
| AV1 alternating with AV2 Pilot | [Applied profiles](regression/PEPEPE-P/frames.csv) | [Verification](regression/PEPEPE-P/verification.json) |
| AV1 Event with AV2 alternating | [Applied profiles](regression/E-PEPEPE/frames.csv) | [Verification](regression/E-PEPEPE/verification.json) |

## Reproduction

From the checkout's `ports/dual/playback` directory, first run the [parent tests](../README.md#reproduce). They provide control runs with the same input history for byte-for-byte checks. Use a fresh build directory and the same notebook environment. The compiler command can run in the existing SCU200 build container with the output folder as its working directory.

```bash
set -euo pipefail
D=$(realpath ../../../build/ddr-playback)
W="$D/run-drone2"
A=profiles/final
F="$W/paired-final"
B="$W/profiles"
bash "$A/stage.sh" "$W/tune" "$F"
(cd "$F" && bash compile.sh)
bash "$A/run.sh" "$W/tune" "$F" "$W/compare30/candidate" "$D/benchmark/inputs"
python3 -B "$A/record.py" "$F" "$B"
python3 -B "$A/video.py" "$F/example/candidate/town" "$F/AV1-Event_AV2-Pilot.mp4" \
    --decoder "$(git rev-parse --show-toplevel)/codecs/av2/tools/build/bin/avmdec"
bash "$A/regression.sh" "$W/tune" "$F" "$W/compare6/candidate" "$D/benchmark/inputs"
python3 -B "$A/record.py" "$F" "$B" --regression
```

`record.py` rejects a wrong profile, late frame, changed input, packet, decoder output, score or incomplete log. It checks each stream against the control matching that encoder's full schedule. The three slow-coast regressions swap roles and alternate each encoder separately on a mixture of key and inter pictures.

[Original Calvillo aerial footage](https://commons.wikimedia.org/wiki/File:Vista_a%C3%A9rea_de_Calvillo_en_movimiento_hacia_el_sur_rumbo_al_Templo_de_Guadalupe.webm) by Luisalvaz, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The excerpt was resampled, encoded, decoded and annotated. The preview is slowed and silent.
