# HawkEye build and replay tests

Use Python 3.11 or later. The Icarus models also need `iverilog`, `vvp` and a C compiler. Run the control, DDR, DMA and host regressions from any working directory with a new output directory.

```sh
python3 "$REPO/loadouts/hawkeye/tests/run_unit_models.py" "$RUN/unit-models"
```

Add `--assets "$ASSETS"` and provide Verilator to run the exact fitted P1 PIO-offer and P2 Bank A early-write, H2C and PHY launch regressions. The launcher materializes both input projects from checked sources. The host suite exercises 19,200 mock completions and checks that fault cases withhold acknowledgements or preserve the image until safe retirement. [Quartus asset setup](../quartus/README.md)

| Test | Entry point | Evidence |
| --- | --- | --- |
| First- and second-generation P8 diagnostic | [P8 RTL replay and transcript comparator](p8-first-au/README.md) | Exact 1,945-byte synthetic fixture, 487 host writes, 61 codec reads, and duplicate, wrong-mask and wrong-address cases |
| ProRes → AV1 native model | [P1 40 Hz PIO-offer replay](p1-native-replay/README.md) | Exact board source, 24 pictures, 72 recorded events and two AV1 decoders with locally supplied fixtures |
| Original Blackmagic ProRes LT UHD ingest | [Decoder, FPGA scaler and board-top RTL replay](prores-lt-functional/README.md) | Original camera packets, exact scaler samples, 1080p AV1 and HEVC output and a modeled 32 Hz release schedule |
| 1080p and UHD HEVC → AV1 native models | [Full-board HEVC RTL replay and capture scorer](hevc-native-replay/README.md) | Exact 24-picture synthetic GOP inputs and output oracles, timestamp checks and independent AV1 decoding |
| 1080p HEVC → AVC and HEVC native models | [Registered Bank A row replay](hevc-pcm-native-replay/README.md) | Exact 24-picture PCM outputs, matched DDR and PCIe timing boundaries, and stock decode against pinned local PCM oracles |
| ProRes → AVC native model | [Mixed-camera and fault replays](p3-native-replay/README.md) | Byte-exact mixed outputs and same-slot recovery with locally supplied, checked camera fixtures |
| AVC → AV1 camera replay | [Local camera model runner](run_avc_camera_replay.py) | Twelve distinct 1080p AVC I_PCM inputs derived from camera video, exact AV1 model comparison and decoded quality |
| Original Sony AVC UHD ingest | [Native decoder fixture preparation](p5-avc-ingress/README.md#native-uhd-decoder-fixture) | All 435 original compressed access units, signed decode and presentation timestamps, display order and exact original packet reconstruction |
| In-house Sony UHD AVC decoder | [RTL component tests](../transcoder/avc_uhd/README.md) | Exact original slice headers, CABAC arithmetic and contexts, picture order, and 4×4 and 8×8 reconstruction blocks |
| P2 BAR staged-read experiment | [Directed completion test](p2-bar-read-stage/README.md) | Full completion payload and framing, posted-write cycle order, malformed requests and transmitter backpressure |
| Common PR static shell | [V13–V18 source builds and SG, BAR and ProRes comparisons](../quartus/common-pr/README.md) | Preserved per-revision inputs, 18,150 V17 capture comparison cycles and 145 checked ProRes vectors |
| Common PR 1440p HEVC to AV1 | [V14–V18 persona 10 source materialization and test](../quartus/common-pr/README.md#materialize-a-source-project) | 11 vendor asset hashes and the 1440p route, CABAC include and AV1 ROM pins |
| Physical JTAG and serial BAR0 | [Portable board replay](board/README.md) | Explicit endpoint and image selection, exact encoded receipts, board lock and optional SRAM restoration |
| Fixed HEVC BAR0 pace | [1080p 32 Hz package](paced-pio/hevc-1080p-32hz/README.md) and [UHD 15 Hz package](paced-pio/hevc-uhd-15hz/README.md) | Exact producer, scorer and synthetic fixture for each fixed profile |
| ProRes → AV1 40 Hz host | [Stretch cadence and farm protocol tests](stretch40/README.md) | Restored-state handling, timing gate, immutable capture checks and archived fixture replay |
| Linux native DMA module | [Source profile preparation](../transcoder/bench/native_dma/profiles/README.md) | Hash-checked module C sources and firmware identity |
| Decoded output quality | [PSNR, SSIM and VMAF scorer](score_output_quality.py) and [HEVC baseline replay](run_hevc_quality_baseline.py) | Matched 1080p, 1440p and UHD I420 pairs, frame-level scores, playback bitrate and regression checks |

## Original camera playback

The Blackmagic native capture verifier checks the entire pacing journal and retains one encoded group. Its receipt maps each sequence back to the original packet PTS, DTS, and duration. Use the mux command to package the first occurrence of each retained picture at the camera's 30000/1001 cadence. It stream-copies the encoded video and checks every resulting MP4 packet timestamp. [Native capture verifier](../transcoder/bench/verify_prores_camera_native.py) · [ProRes LT fixture and model commands](prores-lt-functional/README.md)

```sh
python3 "$REPO/loadouts/hawkeye/transcoder/bench/mux_prores_camera_output.py" \
  "$CAPTURE_RECEIPT" "$RETAINED_GROUP" "$DEMO_MP4" --ffmpeg "$FFMPEG" --ffprobe "$FFPROBE"
```

## Decoded output quality

After capture, align the decoded output and the source-derived reference in presentation order. Export both as visible-plane, tightly packed 8-bit I420 with matching frame counts and geometry. Run the scorer with FFmpeg built with libvmaf. The byte count is the encoded elementary stream size for exactly the pictures measured. Use `--fps` to convert bytes to bitrate at the evaluated cadence. Record header timing and presentation timestamps separately.

```sh
python3 "$REPO/loadouts/hawkeye/tests/score_output_quality.py" \
  --ffmpeg "$FFMPEG" --geometry 1080p --fps 32 --elementary-bytes "$ELEMENTARY_BYTES" \
  --decoded "$DECODED_I420" --reference "$REFERENCE_I420" \
  --independent-decoded "$OTHER_DECODER_I420" \
  --expect-decoded-sha256 "$FROZEN_RECONSTRUCTION_SHA256" > "$QUALITY_JSON"
```

For board qualification, `--independent-decoded` checks that the second decoder reconstructed the same visible samples. Record both decoder versions with the receipt. Use `--require-identical` on all-I_PCM outputs to require exact visible samples after normalization. For full-encoder qualification, pass `--min-duration 10 --min-vmaf-mean 90 --min-vmaf-p05 85 --max-elementary-bps "$BITRATE_LIMIT"` for each held-out clip at its declared bitrate. The scorer prints the measured results and exits with a failure when a requested check fails.

For raw 1080p AV1 captures, the scorer runs both stock decoders and checks geometry, maximum elementary packet size and observed GOP length. Supply matching I420 from the FPGA scaler, the playback cadence, and the declared bitrate, packet and GOP limits. Use `--qualify` for the 10-second and VMAF checks. Label software and hybrid diagnostic sources with their actual simulation scope. [Blackmagic quality study](../../../benchmarks/hawkeye/blackmagic-lt-1080-av1-quality-study.json)

```sh
python3 "$REPO/loadouts/hawkeye/tests/score_av1_capture.py" "$CAPTURE_OBU" "$SCALER_I420" \
  --ffmpeg "$FFMPEG" --ffprobe "$FFPROBE" --qualify \
  --max-elementary-bps "$BITRATE_LIMIT" --max-packet-bytes "$PACKET_LIMIT" \
  --max-gop-frames "$GOP_LIMIT"
```

Pass `--quality-ffmpeg "$FFMPEG"` to `run_unit_models.py` to regenerate the pinned HEVC → AV1 1080p and UHD quality receipts from the committed synthetic fixtures. This uses FFmpeg with dav1d, libaom and libvmaf, plus NumPy for integer area scaling. It checks both decoder hashes, the normalized reference hash, the byte count, and measured metric bounds against the physical baseline. The 1440p command uses the archived 24-picture board capture.

```sh
python3 "$REPO/loadouts/hawkeye/tests/run_hevc_quality_baseline.py" \
  --ffmpeg "$FFMPEG" --geometry 1440p --capture "$HEVC_1440P_BOARD_CAPTURE" > "$QUALITY_JSON"
```

The same baseline command accepts a single 24-picture GOP group from a new HEVC → AV1 board or model capture. Keep the committed baselines fixed for timing, transport and refactor changes. When an intentional codec change alters the reference, publish the new decoded hashes, source-relative scores and bitrate on the same fixtures. [Physical quality baselines](../../../benchmarks/hawkeye/physical-output-quality-diagnostics.json)

For the 40 Hz ProRes → AV1 development replay, verify the complete capture with `p1-native-replay/run.py score`. Take its first six pictures, which occupy 26,854 bytes in the frozen high-detail fixture. Decode those bytes with dav1d and libaom. Use `scaled.i420` from the high-detail fixture generator as the reference, and pass `--fps 40 --elementary-bytes 26854` to the scorer. The receipt pins the capture, reference and both decoded results. [ProRes replay commands](p1-native-replay/README.md) · [Reference generator](../transcoder/codec/detail_fixture.py) · [Measured development baseline](../../../benchmarks/hawkeye/prores-av1-1080-native-high-detail-model-quality.json)

### Local AVC camera replay

Use `run_avc_camera_replay.py` with the archived P5 native Verilator model and standalone AV1 encoder executable. The runner checks their hashes, selects 12 display-order source pictures, scales them to limited-range 1080p I420, and packages them as AVC Constrained Baseline I_PCM. It verifies that this input adaptation preserves every normalized sample. The P5 model checks the restricted AV1 bytes against the standalone oracle at a 32 Hz release cadence. The receipt includes the decoded quality metrics and hashes for both independent AV1 decoders. Keep the source and derived media in the local working directory. [Archived P5 model provenance](../../../benchmarks/hawkeye/avc-av1-1080-native-p-skip-rtl.json)

```sh
python3 "$REPO/loadouts/hawkeye/tests/run_avc_camera_replay.py" \
  "$CAMERA_VIDEO" "$NEW_OUTPUT" --frame-step 36 --ffmpeg "$FFMPEG" --verilator "$VERILATOR" \
  --native-model "$P5_NATIVE_MODEL" --av1-oracle "$STANDALONE_AV1_MODEL"
```

The Sony direct-ingress probe separately uses the untouched 4K H.264 access unit to verify unsupported-header handling and recovery with an accepted control. [Original camera parser test](p5-avc-ingress/README.md) · [Sony model receipt](../../../benchmarks/hawkeye/sony-a7c-avc-av1-1080-model-quality.json)

Audit the archived AVC and HEVC PCM fixtures with FFmpeg's `trace_headers` filter. The fixture root contains the original manifest and output packet bundles. The audit checks packet and stream hashes, reports SPS and VUI signaling, and calculates VCL and Annex B rates at the stated picture cadences. Omit `--fixture` to audit all twelve bundles. [Recorded cadence audit](../../../benchmarks/hawkeye/pcm-annexb-cadence.json)

```sh
python3 "$REPO/loadouts/hawkeye/tests/audit_pcm_annexb.py" \
  "$PCM_FIXTURE_ROOT" --ffmpeg "$FFMPEG" --fixture avc-avc-physical-v1 \
  --ldecod "$JM_DECODER" > "$PCM_AUDIT_JSON"
```

With `--ldecod`, the audit replays the original AVC bytes through FFmpeg and JM. It checks the exact visible I420 size and frozen hash. The archived replay used JM 19.0 at commit `fab245b35f55bdea1ccace6cb334642015b7fffc`, built on Linux with GCC 13 using `CFLAGS=-fcommon make -j1 ldecod`. Point `JM_DECODER` to `bin/ldecod.exe` with the stock `decoder.cfg` beside it. [JM source mirror](https://github.com/linzhenan/JM) · [Recorded decoder hashes](../../../benchmarks/hawkeye/pcm-annexb-cadence.json)

The 1080p PIO source-pin manifest has SHA-256 `690570eb4194182ceb565526e29493446328a604d03c63acd52f0c141d733355`. The UHD PIO source-pin manifest has SHA-256 `828d08999d4ab93a74c39dc960057341704ba1d5f6404622818cfdc7d72f5a86`. Run `prepare_host.py` in a fresh ordinary-user copy of the selected package to verify the pins and compile the BAR helper. Schedule physical runs only with the stated board profile and locally supplied access, fitted image and clock settings. [Measured 1080p PIO receipt](../../../benchmarks/hawkeye/physical-hevc-av1-1080-pio32-600s.json)

Released fixture files here are deterministic synthetic test material. Camera-based replays use the original local fixtures and their recorded digests. Quartus-generated IP, compiled modules, programming images and test output go in local build directories.
