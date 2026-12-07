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
| 1080p and UHD HEVC → AV1 native models | [Full-board HEVC RTL replay and capture scorer](hevc-native-replay/README.md) | Exact 24-picture synthetic GOP inputs and output oracles, timestamp checks and independent AV1 decoding |
| ProRes → AVC native model | [Mixed-camera and fault replays](p3-native-replay/README.md) | Byte-exact mixed outputs and same-slot recovery with locally supplied, checked camera fixtures |
| Common PR static shell | [V13–V15 source builds and V13/V14 SG differential](../quartus/common-pr/README.md) | Preserved per-revision inputs and 17,839 matched RTL cycles |
| Common PR 1440p HEVC to AV1 | [Exact V14 and V15 persona 10 source materialization and test](../quartus/common-pr/README.md#materialize-a-source-project) | 11 vendor asset hashes and the 1440p route, CABAC include and AV1 ROM pins |
| Physical JTAG and serial BAR0 | [Portable board replay](board/README.md) | Explicit endpoint and image selection, exact encoded receipts, board lock and optional SRAM restoration |
| Fixed HEVC BAR0 pace | [1080p 32 Hz package](paced-pio/hevc-1080p-32hz/README.md) and [UHD 15 Hz package](paced-pio/hevc-uhd-15hz/README.md) | Exact producer, scorer and synthetic fixture for each fixed profile |
| ProRes → AV1 40 Hz host | [Stretch cadence and farm protocol tests](stretch40/README.md) | Restored-state handling, timing gate, immutable capture checks and archived fixture replay |
| Linux native DMA module | [Source profile preparation](../transcoder/bench/native_dma/profiles/README.md) | Hash-checked module C sources and firmware identity |
| Decoded output quality | [PSNR, SSIM and VMAF scorer](score_output_quality.py) | Matched 1080p, 1440p and UHD I420 pairs, frame-level scores and playback bitrate |

After capture, align the decoded output and the source-derived reference in presentation order. Export both as visible-plane, tightly packed 8-bit I420 with matching frame counts and geometry. Run the scorer with FFmpeg built with libvmaf. The byte count is the encoded elementary stream size for exactly the pictures measured.

```sh
python3 "$REPO/loadouts/hawkeye/tests/score_output_quality.py" \
  --ffmpeg "$FFMPEG" --geometry 1080p --fps 32 --elementary-bytes "$ELEMENTARY_BYTES" \
  --decoded "$DECODED_I420" --reference "$REFERENCE_I420" > "$QUALITY_JSON"
```

The 1080p PIO source-pin manifest has SHA-256 `690570eb4194182ceb565526e29493446328a604d03c63acd52f0c141d733355`. The UHD PIO source-pin manifest has SHA-256 `828d08999d4ab93a74c39dc960057341704ba1d5f6404622818cfdc7d72f5a86`. Run `prepare_host.py` in a fresh ordinary-user copy of the selected package to verify the pins and compile the BAR helper. Schedule physical runs only with the stated board profile and locally supplied access, fitted image and clock settings. [Measured 1080p PIO receipt](../../../benchmarks/hawkeye/physical-hevc-av1-1080-pio32-600s.json)

Released fixture files here are deterministic synthetic test material. Camera-based replays use the original local fixtures and their recorded digests. Quartus-generated IP, compiled modules, programming images and test output go in local build directories.
