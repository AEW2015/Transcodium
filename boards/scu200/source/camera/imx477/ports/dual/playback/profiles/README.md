# AV1 and AV2 Pilot and Event profiles

[Drone 3 hardware results](../DRONE3.md) · [Independent controls](final/README.md) · [Applied modes for each frame](final/frames.csv) · [AV2 Pilot quantization experiments](pilot/README.md)

## Tested settings

The SCU200 replay image uses **AV1 Event and AV2 Pilot** throughout each flight. The [Vivado staging script](../hw/vivado/stage.py) fixes the two request bits to `2'b01` for `--event-pilot`. The [recorded assignment](final/assignment.json) specifies the same pairing used for the independent RTL example. The other combinations and profile changes below were tested in simulation.

| Codec and mode | Q index | Encoder settings | Mb/s | VMAF v0.6.1 | Drone 3 hardware |
|---|---:|---|---:|---:|---|
| AV1 Pilot | 80 | Luma AC floors 68 / 192 / 384 | 19.740 | 79.03 | Reference only |
| AV1 Event | 80 | Luma AC floors 68 / 134 / 300 | 21.166 | 80.09 | Recording |
| AV2 Pilot | 128 | Disable gain after position 5, prune unit levels after position 10 on keys, use inter cutoff 3 | 12.624 | 70.72 | Flight feed |
| AV2 Event | 128 | Retain gain and use inter cutoff 2 after keys needing over 32 KiB of exceptions | 14.566 | 75.89 | Reference only |

The table compares the same 30 Calvillo pictures, frames 90–119, in [fixed-mode RTL runs](town-summary.csv). Each codec keeps its Q index across modes. AV1 uses a 112 KiB anchor and AV2 a 96 KiB exception store. The [full flights](../DRONE3.md) cover 8,703 pictures and use only the two selected modes.

## Switching in simulation

The [shared-control simulation](modes.patch) starts from [Drone 2](../DRONE2.md). The [independent controls](final/split.patch) give AV1 and AV2 separate requests. These experiments leave the live host ABI unchanged. The routed Drone 3 image has no runtime mode switch.

## Switch contract

* Hold `request_event` high for Event or low for Pilot. [profile_select.sv](profile_select.sv) synchronizes this one-bit level to the codec clock and samples it on the first accepted planar word. Reset selects Pilot. A request arriving too close to a frame boundary may apply one picture later. A pulse shorter than a frame can disappear. Observe `active_event` after the first acceptance to identify the applied selection.
* The selection holds through all planes and the entropy drain. Both cores use it. Forward coefficient choices can change on an inter picture. Header Q indices, reconstruction rules, key memory format and entropy syntax stay constant. There is no forced keyframe on a switch.
* Both profiles keep the 112 KiB AV1 anchor. AV2 uses a 96 KiB exception store with a 17-bit pointer and a hard limit of 98,304 bytes. Overflow still forces a new key. Retention of a larger anchor is tracked separately across work-state resets.
* Pilot uses AV1 floors 68/192/384 and reduces high-frequency energy in AV2 by disabling the boost after position 5, pruning unit levels beyond position 10 on keys and using inter cutoff 3. Event retains AV1 floors 68/134/300, the existing AV2 gain and a cutoff of 2 on inters following keys that required over 32 KiB of exceptions. Existing adaptive inter thresholds below AV1 diagonal 7 remain in place.
* The simulation stimulus changes its request 100,000 cycles into the preceding frame, after the first word. It compares the active mode on every simulated cycle. The final request also toggles to test hold through the last drain. The caller chooses a sequence with `CAM8_MODES` set to a single P or E or exactly one letter per picture. With no variable, the harness drives E from startup. Malformed sequences fail. Simulated profile controls do not implement closed-loop radio rate control.

The [staged changes](modes.patch) follow the existing private staging approach. [Hashes](source.sha256) protect all patched files. The source tree of the existing routed implementation is left intact. The `bench` files drive and observe simulation only. Codec decisions execute in SystemVerilog.

## Results

[Six-frame tests](test-summary.csv) · [Six-frame logs](test-frames.csv) · [One-second town tests](town-summary.csv) · [Town frame logs](town-frames.csv) · [Town v0 and v1 rescoring](town-vmaf.csv)

Verilator 5.020 with idle blanking skipped, 187.5 MHz cycle model. AVM v1.0.0 and FFmpeg libdav1d decoded the native AV2 and AV1 streams. Scores here use the original 1080p VMAF v0.6.1 model. Rates include codec headers and exclude container and bus traffic.

The four six-frame windows ran under P, E and PEPEPE. These 72 pairs included 20 switches, 6 on AV2 inters. The 30-frame town sequence ran under P, E and five frames per mode repeated three times. These 90 pairs included 5 switches, 3 on AV2 inters. All simulations finished within the 6,250,000-cycle period. The worst pair completion was 29.058 ms from playback request through the final diagnostic transfer in the simulated interface. That excludes real PCIe, radio and glass-to-glass latency. These tests reuse images and must not be treated as 162 distinct source pictures.

| Calvillo town, 30 pictures | AV1 Mb/s | AV1 v0 | AV2 Mb/s | AV2 v0 | Max pair ms |
|---|---:|---:|---:|---:|---:|
| Pilot | 19.740 | 79.03 | 12.624 | 70.72 | 19.510 |
| Event | 21.166 | 80.09 | 14.566 | 75.89 | 20.104 |
| Switch every five pictures | 20.450 | 79.57 | 13.716 | 73.25 | 20.104 |

AV2 kept the same alternating key/inter schedule in all three town runs. Every AV1 town picture was a key. Both codecs used inters on slow coast. The largest six-frame fast Rockies AV2 packet fell from 146,517 bytes in Event to 130,146 in Pilot. Mean v0 on that short scene fell from 93.81 to 88.11. Slow Rockies fell from 76.34 to 67.67. None of this demonstrates safe piloting or a sustained radio cap.

## Reproduce

Start in `ports/dual/playback` with the camera notebook environment and the original Drone 2 simulator in `$W/tune`. Use the [Drone 2 reproduction](../DRONE2.md#reproduction) procedure to build that simulator and prepare the original inputs. The stage requires a new output directory. Compiling needs Verilator 5, GNU Make and a C++ compiler. Run the compiler in the local SCU200 container or in an equivalent environment.

```bash
set -euo pipefail
D=$(realpath ../../../build/ddr-playback)
W="$D/run-drone2"
export SCU200_AV1_FIXED_ASSETS="$(realpath ../../../build/dual-assets)"
B="$W/profiles"
bash profiles/stage.sh "$W/tune" "$B"
(cd "$B" && bash compile.sh)
# Skip either control generation if the indicated results already exist.
python3 -B drone2_bench.py "$D/adapt/q128" "$W/tune" "$W/compare6" \
    --frames 6 --jobs 3 --inputs "$D/benchmark/inputs"
python3 -B drone2_bench.py "$D/adapt/q128" "$W/tune" "$W/compare30" \
    --frames 30 --jobs 3 --inputs "$D/benchmark/inputs"
bash profiles/test.sh "$W/tune" "$W/compare6/candidate" "$B" "$D/benchmark/inputs"
bash profiles/town.sh "$W/tune" "$W/compare30/candidate" "$B" "$D/benchmark/inputs"
python3 -B profiles/check.py "$B" --town
# Optional VMAF v1.0.16 3H rescore with an FFmpeg build embedding the model.
python3 -B profiles/rescore.py "$B" "$D/benchmark/inputs" "$(git rev-parse --show-toplevel)/codecs/av2/tools/build/bin/avmdec"
```

For a different schedule with six frames, reuse the same simulator and choose a new output directory.

```bash
CAM8_MODES=EEPPEP python3 -B drone2_bench.py "$W/tune" "$B" "$B/custom" \
    --frames 6 --windows town --jobs 1 --inputs "$D/benchmark/inputs" \
    --reuse-baseline "$W/compare6/candidate"
```

The simulation tests compare source hashes, native bitstream integrity, decoder versions, scores, mode timing and paired completion. They do not verify behavior on every clip or guarantee conformance for every possible input. The compile log retains existing width warnings.

## Hardware work remaining for runtime switching

Carry a mode bit with each submitted descriptor through the existing clock-crossing FIFO. Preserve the association between a queued frame and its request. Latch the mode with the accepted camera token or first replay beat, then echo the applied mode in a versioned result footer. The current paired ABI reserves those bits. Update the corresponding parser and test both versions. A direct camera control level can instead use the synchronizer here if queued requests have no individual mode contract.

Verify resource mapping of the expanded exception memory, overflow, backpressure, reset, mode CDC, routing and frame deadlines. Run all four full-length replays with the same pixels and score afterward. Separately measure J31-to-display age, loss recovery and operator visibility on a safe simulator task. A Pilot request should take priority over automatic Event selection.
