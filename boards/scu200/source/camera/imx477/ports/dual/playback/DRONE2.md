# Drone 2 on the SCU200

[Notebook](../../../camera-drone-lpddr.ipynb) · [Baseline measurements](hw/RESULTS.md) · [Source clips and licenses](hw/media/README.md) · [LPDDR replay and timing definitions](hw/README.md)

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
