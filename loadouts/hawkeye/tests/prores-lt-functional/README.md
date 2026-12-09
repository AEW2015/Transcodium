# Blackmagic ProRes LT decode, scale, and native replay

The original camera MOV contains 3840×2160 ProRes 422 LT (`apcs`) at `30000/1001` fps. The isolated test passes byte-copied compressed packets to the same decoder and 2× scaler RTL selected by the P1 and P4 Quartus manifests. It verifies the decoder's 10-bit 4:2:2 samples and the scaler's 1920×1080 NV12 surface against independent reference data, including with memory and pixel backpressure. The reference surfaces are comparison data only. [Two-picture receipt](two-packet.json)

From the repository root, set `CLIP` to the private MOV and `WORK` to a fresh output directory. Use Python 3.11 with NumPy, FFmpeg, Verilator, Make, and a C++ toolchain.

```sh
tests="$PWD/loadouts/hawkeye/tests/prores-lt-functional"
python3 "$tests/run.py" "$WORK" prepare "$CLIP"
python3 "$tests/run.py" "$WORK" run p1 uhd
python3 "$tests/run.py" "$WORK" run p1 hd
python3 "$tests/run.py" "$WORK" run p4 hd
```

`prores_frame_decode_tb.cpp` is the workspace-authored decoder and scaler bench from the Agilex 5 HEVC/AV1 verification work. Its SHA-256 is recorded in the two-picture receipt. Use `--ffmpeg` on `prepare` or `--verilator` on `run` to select tools outside `PATH`.

## Native board-top model

The board-top simulations pass only original compressed UHD packets through simulated PCIe and DDR. They exercise RTL decode, downscale, encode, and output fencing. P1 submits six consecutive source packets once and checks exact AV1 output with libdav1d and libaom. P4 submits the same six packets twice and checks exact HEVC output with FFmpeg and libde265. The 32 Hz model release schedule is independent of the camera's display rate. [Board-top model receipt](board.json)

Set `ASSETS` to the checked external assets described in the [Quartus setup](../../quartus/README.md). Use fresh directories for `SIX`, `ORACLE`, and `MODEL`. The oracle command uses the actual P1 scaler capture to generate comparison streams. It runs the standalone AV1 reference RTL with the workspace-authored `av1_dc_gop1080_tb.cpp`, assembles the HEVC I_PCM stream with the checked headers and existing PCM reference helpers, and verifies both against the pinned encoded and decoded hashes. It also splits the camera input into individual original ProRes packets. This step requires FFmpeg with libdav1d and libaom and the `dec265` executable.

```sh
hawkeye="$PWD/loadouts/hawkeye"
python3 "$tests/run.py" "$SIX" prepare "$CLIP" --count 6
python3 "$tests/run.py" "$SIX" run p1 hd
python3 "$tests/oracles.py" "$SIX" "$ORACLE"
python3 "$hawkeye/quartus/prepare.py" --profile prores-av1-1080p-native-write-range-v6 "$ASSETS" "$MODEL/p1-project"
python3 "$hawkeye/quartus/prepare.py" --profile prores-hevc-1080p-native-duplex "$ASSETS" "$MODEL/p4-project"
python3 "$tests/board_top.py" p1 run "$MODEL/p1-project" "$ORACLE" "$ORACLE" "$MODEL/p1"
python3 "$tests/board_top.py" p4 run "$MODEL/p4-project" "$ORACLE" "$ORACLE" "$MODEL/p4"
```

The P1 bench is derived from the checked-in [P1 native replay](../p1-native-replay/rtl/board_tb.sv) by changing its fixture count from 24 to six. The P4 bench is the workspace-authored native mixed-12 read-cuts/DC-W16 testbench preserved byte-for-byte. The receipt pins both input and compiled bench sources. Both replays use the checked Quartus source lists and common endpoint models. To check an existing transcript and capture, use `board_top.py p1 score TRACE CAPTURE` or `board_top.py p4 score TRACE CAPTURE`.

## Three-second native DMA smoke

Prepare the original packet inventory, seal it with the regenerated comparison streams, and build the checked host and firmware inputs. Use `PERSONA=1 ROUTE=p1` for AV1 or `PERSONA=4 ROUTE=p4` for HEVC. Use fresh `PACKETS`, `FIXTURE`, and `HOST` directories. The staged firmware repeats six distinct pictures for 96 releases at 32 Hz and caps the diagnostic to three seconds.

```sh
bench="$hawkeye/transcoder/bench"
python3 "$bench/prepare_prores_camera_input.py" "$CLIP" "$PACKETS" --frames 60
python3 "$bench/seal_prores_camera_replay.py" "$PACKETS" "$ORACLE" "$FIXTURE" --persona "$PERSONA"
python3 "$bench/prepare_prores_camera_native.py" "$FIXTURE" \
  "$MODEL/$ROUTE-project/preparation.json" "$MODEL/$ROUTE/result.json" "$HOST"
```

Use the exact fitted image after the routed timing and named path checks pass. Authorize the board-side run with the matching farm kernel module and firmware. Pass the capture, image, timing receipt, module, campaign logs and farm exit receipt to `verify_prores_camera_native.py`. It checks the pacing journal, independent decodes and restoration evidence before reporting a physical result. Use the [camera playback command](../README.md#original-camera-playback) to stream-copy the independently verified capture at the original timestamps. The [hardware acceptance plan](../../../../docs/hawkeye-hardware-demo-plan.md#original-camera-inputs-and-fpga-downscaling) requires a later 60-picture run and the paced qualification separately.

## Sixty distinct HEVC pictures

Prepare and check the first 60 original Blackmagic pictures before expanding the physical campaign. The oracle uses the exact samples from the joined P4 ProRes decoder and FPGA scaler RTL. It preserves the original ProRes packet bytes and checks every lossless HEVC picture using FFmpeg and libde265. The sealed fixture retains the camera timestamps.

```sh
tests=loadouts/hawkeye/tests/prores-lt-functional
bench=loadouts/hawkeye/transcoder/bench
python3 "$bench/prepare_prores_camera_input.py" "$CLIP" "$PACKETS_60" --frames 60 --ffmpeg "$FFMPEG"
python3 "$tests/run.py" "$SCALER_60" prepare "$CLIP" --count 60 --ffmpeg "$FFMPEG"
python3 "$tests/run.py" "$SCALER_60" run p4 hd --verilator "$VERILATOR"
python3 "$tests/oracles.py" "$SCALER_60" "$ORACLE_60" --hevc-sixty --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$bench/seal_prores_camera_replay.py" "$PACKETS_60" "$ORACLE_60" "$FIXTURE_60" --persona 4
python3 "$tests/qualify_timing_candidate.py" p4 replay "$P4_CONTROL" "$P4_CANDIDATE/model-project" \
  "$PACKETS_60" "$ORACLE_60" "$MODEL_60" --sixty --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

`P4_CONTROL` is the prepared baseline, and `P4_CANDIDATE` is the exact staged packed-reader timing candidate or a derived transport candidate. The model submits the 60 original packets once at 32 Hz with the board-top PCIe and DDR endpoints. The registered DMA candidate matched all 60 outputs and both stock decoders at 32.007 modeled fps. The worst release-to-host latency was 38.705 ms, with zero 50 ms misses. [Board-top simulation receipt](p4-address/sixty-native-replay.json)

The ten-minute P4 staging command uses the verified sixty-picture group for 19,200 releases. The native journal records every release, and its compact capture retains the first full group for independent decode. Build the generated driver for the farm kernel and bind its firmware and the timing-qualified image in the route's exact board grant. The capture verifier accepts this profile alongside the three-second smoke. [Exact farm setup and restoration](farm-campaign.md)

```sh
python3 "$bench/prepare_prores_camera_native.py" "$FIXTURE_60" \
  "$P4_CANDIDATE/fit-project/preparation.json" "$MODEL_60/result.json" "$HOST_60" --seconds 600
```

## Full Blackmagic camera scaler replay

The original LT recording contains 135 UHD pictures over 4.5045 seconds. The decoder and FPGA downscaler matched all 3,110,400 NV12 samples on every picture in both model schedules. The slowest stalled picture took 2,196,139 cycles, or 56.92 fps at 125 MHz for decode and scaling. The first 60 scaler rasters match the earlier board-model fixture. `--hd-only` streams the independent UHD comparison and keeps the compressed input, 1080p comparison and RTL output. [Full-camera scaler receipt](blackmagic-all-135-scaler.json)

```sh
python3 "$tests/run.py" "$FULL_SCALER" prepare "$CLIP" --count 135 --hd-only --ffmpeg "$FFMPEG"
python3 "$tests/run.py" "$FULL_SCALER" run p4 hd --jobs 1 --verilator "$VERILATOR"
python3 loadouts/hawkeye/transcoder/av1/mode/stripe_quality/run_stripe_quality.py \
  "$FULL_SCALER/p4-hd/rtl-1080p.nv12" "$FULL_QUALITY" --source-is-nv12 --frames 135 \
  --probe-qindex 118 --luma-frequencies 22 --probe-tile-capacity 65534 --probe-packet-capacity 131072 \
  --merge-regular-normalize --compare-software --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

To replay the full clip through the P4 board-top RTL, use the 135-picture scaler capture to build expected PCM HEVC packets, then give the native model the original ProRes packets. The testbench compares every C2H byte and records the original camera PTS and DTS from each completion. It releases the pictures on the 32 Hz test grid and measures quality at the original 30000/1001 playback rate. The host testbench loads one packet per active DMA direction to keep simulator memory bounded.

```sh
python3 "$tests/oracles.py" "$FULL_SCALER" "$FULL_P4_FIXTURE" --hevc-full-clip
python3 "$tests/qualify_timing_candidate.py" p4 replay "$P4_CONTROL" "$P4_CANDIDATE/model-project" \
  "$FULL_P4_FIXTURE" "$FULL_P4_FIXTURE" "$FULL_P4_MODEL" --full-clip --jobs 1 \
  --quality-reference "$FULL_SCALER/reference-1080p.nv12" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The full-clip score uses VMAF v0.6.1, arithmetic mean, and nearest-rank p05. FFmpeg and libde265 must first decode the captured HEVC to the exact I420 reference. Keep `result.json` and `quality.json` together as simulation evidence for the matched hardware capture.

C7 matched all 135 original ProRes packets and completion timestamps in one board-top RTL replay. Both HEVC decoders matched all 419,904,000 visible I420 bytes from the independent 1080p reference. The run delivered 31.987 modeled pictures/s with a 41.055 ms maximum release-to-host time and zero 50 ms misses. Mean VMAF was 98.802 and p05 was 98.129 at 755.211 Mb/s for the HEVC I_PCM output. [Full C7 replay receipt](p4-address/c7-fullclip-native-replay.json)
