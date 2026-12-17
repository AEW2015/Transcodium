# Drone 2 on the SCU200

[Notebook](../../../camera-drone-lpddr.ipynb) · [Baseline measurements](hw/RESULTS.md) · [Source clips and licenses](hw/media/README.md) · [LPDDR replay and timing definitions](hw/README.md)

[Pilot and Event profile switching in RTL simulation](profiles/README.md) uses an isolated copy of the Drone 2 sources. The results below describe the original board image.

## Full flights measured on hardware

On 17 December 2026 the SCU200 Rev B encoded **8,703 paired frames** using the [routed Drone 2 image](hw/DRONE2-ROUTED.md). Both codecs reduced mean bitrate and improved mean VMAF on every flight relative to their own original settings. **Neither reached the target of a mean above 90.** AV2's highest one-second bitrate increased slightly.

[Full measurements and ten maneuver windows](hw/drone2-hardware.csv) · [Input, bitstream and decoder hashes](hw/drone2-streams.json) · [Original image results](hw/RESULTS.md)

Each arrow goes from Drone 1 to Drone 2. All numbers use the full normalized 1080p timeline. Aggregate means weight each picture equally. Peaks use 30 successive pictures within the same flight.

| Flight | Frames | AV1 Mb/s | AV1 VMAF | AV2 Mb/s | AV2 VMAF |
|---|---:|---:|---:|---:|---:|
| Freestyle | 1,271 | 13.09 → 11.67 | 80.37 → 86.12 | 8.73 → 8.62 | 81.49 → 82.56 |
| Calvillo | 1,234 | 22.46 → 19.23 | 74.42 → 80.31 | 16.14 → 15.86 | 75.93 → 76.73 |
| Coast | 3,098 | 10.22 → 8.90 | 85.96 → 87.06 | 6.05 → 5.92 | 84.03 → 84.67 |
| Rockies | 3,100 | 25.07 → 21.52 | 80.40 → 85.50 | 18.71 → 18.55 | 83.12 → 83.71 |
| **All** | **8,703** | **17.67 → 15.27** | **81.53 → 85.41** | **12.38 → 12.22** | **82.19 → 82.89** |

| Metric | AV1 | AV2 |
|---|---:|---:|
| Change in mean bitrate | −13.58% | −1.28% |
| Change in mean VMAF | +3.88 | +0.71 |
| Highest second in Mb/s | 37.39 → 35.38 | 32.67 → 32.88 |
| Change in highest second | −5.37% | +0.63% |
| Keyframes | 6,685 → 6,099 | 6,255 → 6,260 |
| Pictures above 90 | 1,563 → 2,283 | 1,440 → 1,625 |

The fast Rockies window is the hardest case for bitrate. AV2 averaged 30.66 Mb/s at 99.41 VMAF over those four seconds, compared with 24.53 Mb/s at 77.03 VMAF on the slow Rockies window. Both the busiest AV1 and AV2 seconds contained 30 keys. Freestyle peaks fell from 23.41 to 20.95 Mb/s for AV1 and from 18.13 to 17.94 Mb/s for AV2. The high-detail Rockies sequence remains the limiting case for an AV2 rate ceiling.

### Latency and cadence

| Drone 2 interval in milliseconds | Minimum | Median | 95th percentile | Maximum |
|---|---:|---:|---:|---:|
| AV1 first entropy byte | 0.2284 | 0.2288 | 0.4586 | 0.4588 |
| AV2 first entropy byte | 0.2283 | 0.2291 | 0.9796 | 0.9796 |
| AV1 last entropy byte | 15.90 | 16.35 | 21.15 | 28.99 |
| AV2 last entropy byte | 15.77 | 16.06 | 20.63 | 28.32 |
| Host submission through paired return | 38.63 | 58.74 | 63.04 | 107.45 |

Encoder intervals start at the first accepted planar word. Host measurements include the queue, PCIe, LPDDR5 replay and paired readback. The intervals overlap. Source decoding, scoring, camera exposure and display fall outside these measurements. The host uploaded 36.09 GB and received 30.04 GB of diagnostic data.

All frame IDs and returned raw pixels matched, with zero dropped pictures. Freestyle, Calvillo and the coast sustained 30.000 fps. The Rockies averaged 29.979 fps with 12 extended intervals, including one 71.13 ms gap. The pooled frame-start rate was 29.993 fps. All late intervals followed pictures whose final entropy bytes were ready in under 22 ms. That leaves host scheduling and the transport path to investigate.

### Rockies timing repeats

Two [additional full Rockies replays](hw/drone2-rockies-timing.json) reproduced both original Drone 2 IVF files byte for byte and matched all 3,100 raw input hashes. They are excluded from the four-flight aggregate.

| Trial | Frame starts per second | Extended intervals | Longest interval (ms) | Maximum paired latency (ms) |
|---|---:|---:|---:|---:|
| Original replay with concurrent scoring | 29.979 | 12 | 71.13 | 107.45 |
| Twelve extra pairs queued on host with concurrent scoring | 29.976 | 58 | 42.13 | 74.90 |
| Standard queue after scoring finished | 30.000 | 0 | 33.33 | 65.59 |

The clean repeat demonstrated full-rate operation. Other host jobs varied between runs, so these measurements cannot isolate a single cause for the late starts. For a cadence test, finish capture before running the decoders and VMAF. The optional `record.py --prefetch 12` trial adds about 84 MiB of host source buffering before the first timed DMA. It does not improve the number of late starts here and remains disabled by default. The FPGA uses the same two LPDDR5 input slots throughout.

## Encoder changes

The opt-in profile uses the same clocks, Q80 AV1 and adaptive Q128 AV2 headers as the first drone design. The replay endpoint identifies itself with CPR8 ID `0x80380980`. The earlier replay image uses `0x80380880`. Camera images have distinct IDs. LPDDR5 supplies the same pixels to both encoders and holds diagnostic results. Neither core accesses LPDDR5 for prediction.

* **AV1** retains eight diagonals, expanding the triangular luma transform from 28 to 36 positions including DC. It spends more bits on low frequencies and suppresses weak high-frequency coefficients with thresholds of 68, 134 and 300 for diagonals 1–3, 4–6 and 7. Inter frames keep the block-dependent thresholds on diagonals 1–6. The forward quantizer groups small AC levels to reduce entropy cost and removes chroma mean differences of one or two source levels. Both the coded and reconstructed paths use the resulting values. The compressed anchor grows from 88 to 112 KiB.
* **AV2** preserves the original gain and rounding at scan positions 1–5. Higher positions use a 1/8 magnitude boost and round keyframe ties toward zero. Decoder steps, chroma, adaptive coding, the 32 KiB exception store and the rekey-on-overflow guard stay unchanged.

The [AV1](drone2_av1.py) and [AV2](drone2_av2.py) staging scripts check the incoming SystemVerilog hashes before applying changes on a private copy. The [Vivado staging step](hw/vivado/stage.py) checks the [full output manifest](hw/vivado/drone2.sha256). There are no new host encoder steps.

## RTL simulation

The [ten one-second excerpts](drone2-rtl.csv) total 300 paired pictures per profile. Each excerpt starts at the selected window's first frame and resets both encoders. The peak is the most expensive one-second excerpt. The decoder and VMAF model are the same for both profiles. Latency starts at the issue of the simulated playback request and ends at the last entropy byte. It includes the front-end conversion and excludes PCIe and host software.

| Core | Mean Mb/s | Peak Mb/s | Mean VMAF | Frames above 90 | Keys | Worst last byte (ms) |
|---|---:|---:|---:|---:|---:|---:|
| AV1 original | 16.880 | 37.234 | 79.95 | 56 | 211 | 26.30 |
| AV1 Drone 2 | 15.325 | 34.960 | 85.11 | 83 | 197 | 29.06 |
| AV2 original | 12.861 | 32.408 | 82.87 | 67 | 210 | 25.74 |
| AV2 Drone 2 | 12.656 | 32.590 | 83.68 | 70 | 210 | 28.41 |

AV1 saved 9.21% and gained 5.16 VMAF points. It reduced bitrate in all ten windows and lost 0.24 VMAF on the fast coast. AV2 saved 1.59% and gained 0.81 VMAF points. It improved VMAF on all ten windows but used 0.56% more bits on fast Rockies, the most expensive second. Neither aggregate reached 90. Every simulated pair completed in under 29.06 ms at 187.5 MHz. The test measures cycle counts with blanking skipped. The physically staged adapter also matched the first nine slow coast pictures and both packet streams under random stalls, including the final key followed by two inter pictures.

## AV1 reference capacity

The [decoded-pixel test](hw/tests/anchor_pixels.py) checks the opening keyframe in each window, including the eight padded lines. It uses libdav1d output to form independent predictors, then compares the FPGA worker's reconstructed edges and verifies zero residuals when feeding back the same decoded block. All 20,889,600 luma samples matched across 81,600 blocks. This exercises 83,568 nonzero coefficients on the added diagonal.

The [anchor measurements](hw/anchor-occupancy.csv) show why the highest rates persist. The first keyframe required 151 KiB for Vanny rolls, 157 KiB for the town, 183 KiB for slow Rockies and 251 KiB for fast Rockies. Each exceeded 112 KiB and triggered another keyframe. The other six fit within 83–101 KiB and proceeded to an inter frame. These observations explain the second frame in each excerpt. They do not identify every restart across a whole flight.

## Color and latency tradeoff in simulation

For a separate AV1 control, the simulator restored just the original four chroma ROM entries. These 36 pictures cover the first six frames of each coast and Rockies test plus town and freestyle yaw. PSNR pools the per-plane squared error over the visible samples. Timing starts at playback issue, before the planarizer. These results describe short RTL tests only.

| AV1 trial | Mb/s | VMAF | Y PSNR (dB) | U PSNR (dB) | V PSNR (dB) | Maximum last byte (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Original | 21.011 | 79.79 | 25.36 | 44.78 | 44.79 | 26.30 |
| Drone 2 | 18.631 | 84.51 | 26.11 | 42.54 | 42.35 | 29.06 |
| Drone 2 with original chroma | 19.094 | 84.51 | 26.11 | 44.78 | 44.79 | 29.33 |

The two tuned variants produced identical decoded luma. Restoring baseline chroma cost 2.48% more bits and improved color fidelity. The hardware candidate uses the lower-rate option. AV2 keeps its original chroma decisions. Its separate 18-frame check on the same six excerpt starts found identical U and V planes to the original AV2 decoder output.

## Reproduction

Run from `boards/scu200/source/camera/imx477` with the [original tools and prepared inputs](README.md). Use a fresh output directory for each run. The first two commands that use the detail sources and baseline simulator may be skipped if those builds are already available. Keep the full Git history for the pinned RTL.

```bash
set -euo pipefail
P=ports/dual/playback
D="$PWD/build/ddr-playback"
O="$D/run-drone2"
export SCU200_AV1_FIXED_ASSETS="$PWD/build/dual-assets"
bash "$P/sim/stage.sh" "$D/detail"
CAM8_DRONE_ADAPTIVE=1 CAM8_DRONE=128 CAM8_AV1_CUTOFF=96 \
    bash "$P/sim/build.sh" "$D/detail" "$D/adapt/q128"
CAM8_DRONE2=1 CAM8_DRONE_ADAPTIVE=1 CAM8_DRONE=128 CAM8_AV1_CUTOFF=96 \
    bash "$P/sim/build.sh" "$D/detail" "$O/tune"
python3 -B "$P/drone2_bench.py" "$D/adapt/q128" "$O/tune" "$O/compare30" \
    --frames 30 --jobs 3 --inputs "$D/benchmark/inputs"
B="$O/board"
python3 -B "$P/hw/vivado/stage.py" "$O/tune/probe" "$B"
bash "$P/hw/tests/anchor.sh" "$B" "$O/anchor"
bash "$P/hw/tests/anchor_pixels.sh" "$B" "$O/pixels"
python3 -B "$P/hw/tests/anchor_pixels.py" "$O/pixels" "$O/compare30" --inputs "$D/benchmark/inputs"
bash "$P/hw/tests/build.sh" "$B" "$O/adapter"
"$O/adapter/test-yuy8" "$D/benchmark/inputs/coast-slow/playback.yuyv" \
    "$O/adapter/sample.bin" 9 > "$O/adapter/sizes.txt"
python3 -B "$P/hw/tests/check.py" "$O/adapter" "$O/compare30/candidate/coast-slow" \
    --reference "$D/benchmark/inputs/coast-slow/reference.i420"
(cd "$B" && bash vivado/build.sh route 2)
python3 -B ../../vivado/check_routed_reports.py "$B/route/codec"
(cd "$B/route/codec" && sha256sum -c codec_shell.sha256)
```

The anchor test requires Verilator 5 with timing enabled and checks all 36 coefficient lanes, the exact storage limit and overflow recovery. The simulation runner verifies input hashes, decoder identity, per-frame timing and packet sizes. It discards temporary raw frame copies after scoring. Every simulated excerpt starts with fresh state. A one-second peak needs 30 adjacent pictures. Each full hardware flight instead retains state across the complete normalized timeline. Its peak is the highest rate over any 30 consecutive pictures in the same flight.

After the [hardware startup checks](hw/ROUTED.md#board-startup), load the verified volatile image on the idle board and use the matching driver. The example expects the four original scored flights in `$D/hardware/flights`. It writes the new measurements separately.

```bash
python3 -B "$P/hw/tests/match.py" "$O/matches" --candidate "$O/compare30/candidate"
for clip in freestyle calvillo coast rockies; do
    dest="$O/flights/$clip"
    python3 -B "$P/hw/record.py" "$clip" "$dest" --expect-profile 0x80380980 \
        --image "$B/route/codec/codec_shell.pdi"
    python3 -B "$P/hw/score.py" "$dest"
    python3 -B "$P/hw/preview.py" "$dest"
done
python3 -B "$P/hw/compare.py" "$D/hardware/flights" "$O/flights" "$O/comparison.csv"
python3 -B "$P/hw/watch.py" "$O/flights" "$O/review.html" --clips freestyle coast rockies calvillo
```

The [comparison script](hw/compare.py) requires all 8,703 source pictures to match between the two complete runs. It checks native packets against their recorded hashes, profile IDs, capture timing, raw hashes, decoder identities and scoring settings. Rate includes codec headers and excludes IVF, DMA, diagnostics and preview bytes. AVM v1.0.0 and libdav1d decode the native streams before libvmaf scores the visible 1920 × 1080 output. VMAF does not capture all color changes. These fixed operating points do not establish an equal-quality bitrate curve.
