# SCU200 source and tests

The HEVC and ProRes images share PCIe transport, LPDDR, scaling, and restricted AV1 output. The HEVC path handles one stream of the Main IDR/skip-P subset. The ProRes images accept progressive ProRes 422 Standard. The paired variants use two physical pipelines for 2×60 fps or 4×30 fps UHD-to-1080p workloads. Each DMA job contains two compressed pictures and returns both outputs in order.

| Directory | Source |
| --- | --- |
| [`rtl/common`](rtl/common) | Queued PCIe and DDR transport, clock crossing, NV12 scaler, AV1 |
| [`rtl/hevc`](rtl/hevc) | Restricted HEVC syntax, reference replay and reconstruction |
| [`rtl/prores`](rtl/prores) | ProRes parser, slice entropy, inverse transform and 4:2:2 conversion |
| [`rtl/avc`](rtl/avc) | Fixed-profile AVC I_PCM encoder, decoder and self-test |
| [`vivado`](vivado) | PCIe and LPDDR generation, wiring, constraints and timing checks |
| [`host`](host) | Linux driver, UAPI and compressed-packet capture |
| [`tests`](tests) | Deterministic input generators, scoreboards and reference decoders |

## Run the tests

Install Icarus Verilog, Verilator, GNU Make, a C++ compiler, Python 3 and FFmpeg with `prores_ks`, libaom and libdav1d. Run from this directory.

```sh
tests/run.sh
```

The test runner generates the inputs locally. Its logs and generated media go under `work/test`. Set `SCU200_TEST_OUT` to use another output directory. The Dockerfile provides the same open-source simulation tools on a clean system.

```sh
docker build -t scu200-fpga:2026.2 .
mkdir -p work/test
docker run --rm --network none --memory 4g --cpus 2 \
  --user "$(id -u):$(id -g)" -v "$PWD:/src:ro" -v "$PWD/work/test:/results" \
  -e SCU200_TEST_OUT=/results scu200-fpga:2026.2 bash /src/tests/run.sh
```

| Test | Expected result |
| --- | --- |
| Compressed packet store | Directed 1-, 4-, 8- and 16-beat configurations covering stalls, 4 KiB splits, packet tails, malformed responses, and abort drain |
| Tagged packet reads | Four and eight credits exercise reversed completion order, split and straddled responses, odd tails, and error drain |
| Packet descriptor scheduler | Two- and three-slot ordered dispatch, fencing and retirement with at most two active codec pictures. The three-slot regression covers prefetch, ring wrap and drain on reset. |
| HEVC CABAC | 320 segments, 23,569 bins and 16,384 context-initialization checks |
| ProRes reconstruction | 18,432 ten-bit samples match stock FFmpeg on the generated 144×64 picture. Directed malformed packets are rejected and a clean packet then reconstructs correctly. |
| UHD NV12 → HD AV1 | Three frames and 6,357 bytes match the independent models. Libdav1d and libaom verify all reconstructed pictures. |
| Codec RTL elaboration | Both decoder-to-AV1 tops elaborate with the shared pixel pipeline. |

### Autonomous AV1 residual prototype

The quality frontend accepts packed ProRes packets and emits coordinate-tagged 1080p planar luma and chroma. Its output feeds a block reconstruction and coefficient-coding test. The simulation processes one 16×16 luma block and its two 8×8 chroma blocks per picture. A block uses its prior RTL reconstruction for colocated prediction after the initial picture. Separate residual byte streams exercise the adaptive CDF coder and UltraRAM for all three planes. [Quality and verification results](../../../docs/scu200-video-quality.md#prores-to-av1-residual-simulation)

Run the following from the source directory with Vivado XSim, FFmpeg and libaom 3.8.2. The libaom archive and configuration headers must come from the same build. The optional `SCU200_LIBAOM_PROBE_INCLUDE` points to the probe headers for the lab's instrumented archive.

```sh
python3 tests/prepare_prores_quality.py /path/to/progressive-4k-prores.mov work/quality-fixture
export SCU200_LIBAOM_SOURCE=/path/to/libaom-3.8.2
export SCU200_LIBAOM_BUILD=/path/to/libaom-build
export SCU200_PRORES_QUALITY_OUT="$PWD/work/quality-blocks"
bash tests/run_prores_quality_blocks.sh work/quality-fixture work/quality-fixture/reference.i420
bash tests/run_av1_coeff_tokens.sh work/quality-blocks/oracle
```

The built oracle can also produce a three-picture full-raster software reconstruction and report the residual symbol and byte workload. Use its Y4M result and the same source reference to measure reconstruction VMAF with an FFmpeg build that includes libvmaf.

```sh
work/quality-blocks/reference_oracle 96 --raster work/quality-fixture/reference.i420 work/q96.y4m
ffmpeg -i work/q96.y4m -f rawvideo -pixel_format yuv420p -video_size 1920x1080 \
  -framerate 30 -i work/quality-fixture/reference.i420 \
  -lavfi 'libvmaf=log_fmt=json:log_path=work/q96-vmaf.json' -f null -
```

Use `reference_oracle 148 --raster-motion work/quality-fixture/reference.i420 work/q148-motion.y4m` from the same build to reproduce the directional intra, integer-motion and coefficient-pruning candidate.

### Full-picture storage and header regression

```sh
bash tests/run_av1_picture_contract.sh
```

Run with Vivado XSim and FFmpeg's `trace_headers` bitstream filter. The suite checks source and reference slots through the AXI LPDDR model, all 8,160 scheduled 1080p positions, the DC/horizontal/vertical luma selector, and a key plus two inter headers assembled by the existing two-tile packetizer. The header test uses dummy tile data. [Results and integration plan](../../../docs/scu200-video-quality.md#full-picture-scheduling-reference-storage-and-headers)

With the oracle and I420 fixture from the residual test, run `bash tests/run_av1_block_recon_ddr.sh work/quality-blocks/oracle work/quality-fixture/reference.i420`. The block worker reads pitched source and LAST words, verifies the complete transform and quantization, and drains coefficients and reconstructed words independently under backpressure.

## Recreate the board project

Use Vivado 2026.2 with the SCU200 Rev B preset `xilinx.com:scu200_p:part0:1.1` and the MicroBlaze V preset example. Supply the authorized Rev B endpoint XDC for the PCIe reference clock and PERST. The Tcl regenerates AMD IP locally from the installed catalog. A local license can be mounted via `VIVADO_LICENSE_PATH`, or passed through with `XILINXD_LICENSE_FILE`. Set `FPGA_HOST_NETWORK=1` if the license uses the host NIC or a floating server.

```sh
export VIVADO_HOST_PATH=/path/to/2026.2/Vivado
export SCU200_PCIE_BOARD_XDC=/path/to/rev-b-endpoint.xdc

vivado/run.sh prores wire
vivado/run.sh hevc wire
# Replace wire with route to run synthesis, implementation and timing checks.
```

### Physical AV1 backend replay

`vivado/run.sh prores route av1-replay` builds a diagnostic image with the existing two-slot PCIe DMA and LPDDR shell and a two-tile AV1 encoder backend. It advertises input format `avr1` through the codec driver. The host sends entropy commands and frame headers. The FPGA writes both AV1 tiles into UltraRAM and assembles the frame OBU. This mode isolates the backend from the eventual ProRes decoder and AV1 mode-decision pipeline.

Use `tests/av1_replay_fixture.py <trace-directory> <fixture-directory>` to pack the software oracle's IVF, per-tile byte counts and per-frame range commands. Run `bash tests/run_av1_replay_pcie.sh <fixture-directory>` in the Vivado environment to verify the first two packets through PCIe DMA and the LPDDR model. Once a timing-checked replay PDI is active, run `host/replay_av1.py <codec-device> <fixture-directory> <capture-directory>`. It checks the ABI and input format before allocating a job and verifies the returned keyframe flag, timestamp, tag and emitted bytes for each picture. Use the existing Geto volatile-programming and restore flow.

The Geto image passed both the two-picture smoke and a 120-picture, 1080p30 backend replay. Add `--pace-fps 30` to use the two-slot queue and record latency from scheduled release to DMA-fenced reap. [Native capture and routed utilization](../../../docs/scu200-video-quality.md#geto-av1-backend-replay)

With `--pace-fps 30`, pass `--stream-fixture <fixture-directory>` once for every additional stream. The host interleaves equal-length playlists and saves a verified OBU stream and cadence measurements for each. Use `--sync-releases` to test simultaneous arrival, or `--loops` to repeat closed playlists. The `av1-replay-dma4` build uses the same codec ABI with four PCIe read credits and 16-beat LPDDR input writes. Set `SCU200_AV1_REPLAY_READ_WINDOW=4` for the matching XSim run. [Concurrent replay results](../../../docs/scu200-video-quality.md#concurrent-av1-backend-replay)

### Fixed-mode ProRes-to-AV1

This profile takes a 128×64 viewport at (864, 480) from the scaled 1080p I420 image. It emits two AV1 tiles per picture using DC intra and identity LAST prediction. The test uses three original UHD ProRes LT packets, an independent stock-decoded I420 reference and libaom 3.8.2 for entropy and transform vectors. The FPGA simulation emits the AV1 OBU bytes. Both host decoders must reproduce the RTL reconstruction.

```bash
python3 tests/prepare_prores_quality.py /path/to/prores-lt.mov work/quality-fixture
export SCU200_LIBAOM_SOURCE=/path/to/libaom-3.8.2
export SCU200_LIBAOM_BUILD=/path/to/configured/libaom-build
export SCU200_AV1_FIXED_OUT="$PWD/work/av1-fixed-picture"
bash tests/run_av1_fixed_picture.sh work/quality-fixture

SCU200_AV1_FIXED_PCIE_ASSETS="$SCU200_AV1_FIXED_OUT" \
    bash tests/run_prores_quality_diag_pcie.sh work/quality-fixture
export SCU200_AV1_FIXED_ASSETS="$SCU200_AV1_FIXED_OUT"
bash vivado/run.sh prores route prores-av1-fixed
python3 host/replay_av1.py /dev/scu200-codec-0000:01:00.0 \
    "$SCU200_AV1_FIXED_OUT" work/av1-fixed-native --prores-packets work/quality-fixture
```

For the 128×128 test, set `SCU200_AV1_FIXED_HEIGHT=128` and `SCU200_AV1_FIXED_PRORES=0` in a separate simulation directory to exercise two superblock rows from scaled-I420 input.

The full-picture profile encodes every visible pixel of the 1920×1080 scaled image. Eight neutral luma rows and four neutral rows per chroma plane complete the final 64-pixel superblock row. The AV1 syntax signals 1920×1088 coded and 1920×1080 render dimensions. Compare the padded reconstruction in decoder tests and remove the eight coded padding lines when preparing a 1080p compatibility preview.

```bash
export SCU200_AV1_FIXED_OUT="$PWD/work/av1-full-picture"
SCU200_AV1_FIXED_HEIGHT=1088 bash tests/run_av1_fixed_picture.sh work/quality-fixture
SCU200_AV1_FULL_PICTURE=1 SCU200_AV1_FIXED_PCIE_ASSETS="$SCU200_AV1_FIXED_OUT" \
    bash tests/run_prores_quality_diag_pcie.sh work/quality-fixture
SCU200_AV1_FIXED_ASSETS="$SCU200_AV1_FIXED_OUT" bash vivado/run.sh prores route prores-av1-full
```

Set `SCU200_AV1_FULL_CODEC_MHZ` to `175`, `187.5`, or `200` for the full-picture build. The wire step reports the requested codec clock and both AXI clock frequencies as `AV1_CLOCK_CONFIGURATION`. Confirm the implemented codec period and final setup and hold slack in the routed timing report. The PCIe user clock is 250 MHz.

Set `SCU200_AV1_RETIME_PRORES_WORD=1` in the build and queued PCIe simulation to reproduce the 175 MHz timing-cut frontend. It registers the ProRes variable-length word prefix before value decoding. Compare the dense ProRes cycle count before selecting this profile for larger input packets.

Repeat the full-picture pin test at the board's 187.5 MHz codec clock with one job outstanding. Run both configurations against the same assets so the runner checks every OBU byte and DMA fence. The `AV1_CODEC_PROFILE`, `QUEUED_CDC_SERVICE`, and `QUEUED_CDC_DEMAND` lines record codec cycles, per-job latency, and memory traffic. Stage counters can overlap.

```bash
export SCU200_AV1_FULL_PICTURE=1 SCU200_AV1_FIXED_PCIE_ASSETS="$SCU200_AV1_FIXED_OUT"
export SCU200_PRORES_PIN_CODEC_KHZ=187500 SCU200_PRORES_PIN_HOST_QUEUE_DEPTH=1
SCU200_PRORES_DIAG_OUT="$PWD/work/av1-serial-pins" \
    bash tests/run_prores_quality_diag_pcie.sh work/quality-fixture
SCU200_AV1_PARALLEL_TILES=1 SCU200_AV1_WINDOW_MEMORY=1 SCU200_AV1_PACKED_ROWS=1 \
    SCU200_PRORES_DIAG_OUT="$PWD/work/av1-window-pins" \
    bash tests/run_prores_quality_diag_pcie.sh work/quality-fixture
```

The same three backend options are available as environment variables for `vivado/run.sh prores wire|route prores-av1-full`. The window option adds 128×64 source, LAST, and reconstruction storage per tile with up to four outstanding AXI reads. Packed rows use the window to return source and LAST together. Run `bash tests/run_av1_window_store.sh`, `bash tests/run_av1_windowed_word_ddr.sh`, and `bash tests/run_av1_picture_contract.sh` for focused memory, reset, queue, row reader and geometry tests. [Full-picture performance experiments](../../../docs/scu200-video-quality.md#full-picture-path-to-30-fps)

Add `SCU200_AV1_DUAL_SOURCE=1` and `SCU200_PRORES_PIN_HOST_QUEUE_DEPTH=2` to the windowed packed simulation to overlap capture and encode using two LPDDR source slots. The same dual-source switch applies to a full-picture Vivado build. `AV1_DUAL_SOURCE` logs show when accepted source words and compressed packets overlap AV1 encoding. Run `bash tests/run_av1_dual_source_reset.sh work/quality-fixture "$SCU200_AV1_FIXED_OUT"` to check reset with accepted reads and writes outstanding. After a timing-clean volatile image is available, `host/replay_av1.py` accepts `--queue-depth 2` for an unpaced two-job test or `--pace-fps 30` for fixed-rate replay. Use `--frames N` for a longer ProRes fixture with matching per-picture OBU references.

Set `SCU200_AV1_TILE_ADDRESS_WIDTH=17` in the full-picture simulator and Vivado runner to select 128 KiB per tile. The default 16-bit mode provides 64 KiB. The 120-picture software reference has a safe prefix of 67 pictures at the default capacity. It stays within the existing 192 KiB output slot. [Continuous footage and capacity](../../../docs/scu200-video-quality.md#continuous-blackmagic-reference)

Use `bash tests/run_av1_tile_capacity.sh` to verify packed tile reads beyond 64 KiB, overflow, and AV1 packet framing. Build a continuous fixture from the same source movie used for the verified three-picture assets with `bash tests/run_av1_continuous_fixture.sh /path/to/prores-lt.mov work/quality-fixture "$SCU200_AV1_FIXED_OUT" 120`. Set `SCU200_AV1_CONTINUOUS_OUT` to choose its output location. It validates the three-picture prefix and checks every reconstructed picture with both stock decoders.

Set `SCU200_AV1_TILE_COUNT=4` on the fixture command to generate the 512/512/448/448 operating point from the same original movie and verified two-column header templates. The first 120 Blackmagic packets rebuild **12,578,457 AV1 bytes** and fit 64 KiB per tile. The runner generates the Vivado CDF and DCT inputs, verifies every original input packet in the three-picture prefix, and compares the complete reconstruction with both stock decoders. [Four-column measurements](../../../docs/scu200-video-quality.md#four-entropy-lanes-for-higher-cadence)

With packed rows and parallel tiles enabled, add `SCU200_AV1_OVERLAP_INTER_PLANES=1` to let the existing luma and chroma transforms operate together on inter pictures. The exact PCIe test reports the overlap under `AV1_INTER_PLANE_PROFILE`. The same setting is available to the full-picture Vivado runner.

Set `SCU200_AV1_ENTROPY_FAST_PATH=1` in the full-picture Vivado runner or the fixed AV1 PCIe simulation to let symbols that emit zero bytes retire directly. Adaptive CDF updates, emitted bytes, carry propagation, and tile termination still use the same coding rules.

Set `SCU200_AV1_ENTROPY_COMMIT_RETIRE=1` to retire zero-byte symbols at arithmetic state commit. With 128 KiB tile storage and the parallel inter-plane scheduler, the 83–85 Blackmagic stress fixture matched all 317,073 output bytes and all three DMA fences at 38.66 modeled fps. Use the same switch for synthesis and simulation when comparing this mode.

Set `SCU200_AV1_SIGN_RECORD_REUSE=1` to collect nonzero signs during coefficient magnitude coding. The two-tile configuration matched all 317,073 bytes from the same stress fixture at 40.83 modeled fps. With reconstructed LAST preloaded for the actual 117–119 continuous sequence, it matched 426,184 bytes and three fences at 33.32 modeled fps. The continuous test uses a simulation-only starting reference so it can measure the late-picture workload directly.

Set `SCU200_AV1_COEFF_BLOCK_SLOTS=8` with parallel tiles in the Vivado and PCIe simulation runners to buffer eight coefficient blocks per tile. The standard configuration uses two slots. `tests/run_av1_picture_contract.sh` verifies filling, wraparound, simultaneous publication and retirement, and reset at both queue depths. The eight-slot 187.5 MHz prototype reproduced the true late inter sequence at **36.84 modeled fps**, with all bytes and DMA fences intact. [Measured late-picture comparison](../../../docs/scu200-video-quality.md#continuous-blackmagic-reference)

The reconstruction window registers accepted writes before the BRAM array. Run `bash tests/run_av1_window_store.sh` and `bash tests/run_av1_windowed_word_ddr.sh` to verify that same-bank flushes wait for those writes and a soft reset never publishes discarded reconstruction. The 187.5 MHz two-column Geto checkpoint pairs this path with 128 KiB per tile, dual LPDDR source slots, parallel tiles, packed rows, luma/chroma inter overlap, arithmetic-commit retirement and sign reuse. It reproduced all 120 Blackmagic pictures with stock AV1 decoding at 1080p visible. [Exact replay, image utilization and cadence](../../../docs/scu200-video-quality.md#geto-full-picture-blackmagic-replay)

For a sustained native test, first verify one complete continuous fixture on the timing-clean image. Then use `--frames 120 --loops 150 --pace-fps 30 --queue-depth 2 --verify-only` with the 120-picture ProRes fixture and its AV1 references. The runner resets codec reference state at the start of each repeated keyframe sequence. It keeps the global PTS and release schedule continuous, checks every output, and writes latency and cadence data without copying the video again.

The simulator and the oracle require the pinned libaom static library and its generated headers. Set `SCU200_LIBAOM_PROBE_INCLUDE` if the local libaom build uses an external include overlay. The generated transforms and CDF initialization file come from the simulator output. To measure the encoder alone, run `vivado -mode batch -source /path/to/source/vivado/av1_fixed_ooc.tcl -tclargs "$SCU200_AV1_FIXED_OUT"` from a fresh output directory. The board build uses the usual Vivado, Rev B XDC and license variables. Program the timing-clean volatile image via the Geto recovery procedure before the native command. The image advertises `p4a1` and the smoke verifies DMA metadata and exact AV1 bytes for the three original packets. [Verification and performance measurements](../../../docs/scu200-video-quality.md#prores-to-av1-fixed-mode-picture-proof)

### ProRes quality frontend diagnostic

`vivado/run.sh prores route prores-quality-diag` builds the sample-preserving ProRes frontend with the Gen4 ×4 PCIe, DMA and LPDDR shell. The image advertises `pqd1` and returns a 48-byte report containing a rejection status, a frontend cycle counter and three plane-level sample counts and checksums. The host computes the expected checksums from stock-decoded and scaled I420. The smoke sends three original compressed packets and one malformed packet.

```sh
bash tests/run_prores_quality_diag_pcie.sh work/quality-fixture
python3 host/prores_quality_diag.py prepare work/quality-fixture work/quality-diag-native
python3 host/prores_quality_diag.py native /dev/scu200-codec-0000:01:00.0 work/quality-diag-native work/quality-diag-capture
```

Use the existing Geto volatile-programming and restore procedure before the native command. Add `--paced-frames 120` for a four-second 30 fps test of the valid packets. [Diagnostic verification and scope](../../../docs/scu200-video-quality.md#prores-quality-frontend-diagnostic)

Each run starts in a fresh directory under `work/`. The implementation uses the common transport with a profile-specific codec and packet limits. The HEVC profile uses the shared requester from the newer ProRes build. The lab capture rates and image hashes in the [build inventory](../README.md) belong to their original routed images. Both consolidated profiles passed the Vivado 2026.2 wiring flow, which reported AXI USER-width warnings at the SmartConnect-to-LPDDR boundaries.

The 12 GiB build container runs one Vivado project job at a time by default. `SCU200_VIVADO_JOBS` sets the project job count for hosts with a measured memory budget.

The experimental `vivado/run.sh prores route prores-reread16` build raises the compressed-input LPDDR read burst from four to sixteen 32-byte beats. Packet writes still use four beats, and the queue still holds two in-flight pictures. The [architecture study](../../../docs/scu200-fpga-transcode-architectures.md) describes the workload and measurement procedure.

The `prores-stripe` and `prores-stripe3` variants use the streaming pixel path with two and three ProRes entropy lanes respectively. They retain compressed packets in LPDDR and pass reconstructed rows directly to the AV1 block accumulator. Run `bash tests/run_prores_stripe.sh` for a generated UHD ProRes A/B or supply a prepared ProRes fixture directory. Set `SCU200_STRIPE_LANES=3` to exercise the three-lane candidate. [Streaming experiment and bandwidth budgets](../../../docs/scu200-streaming-prores.md)

Use `vivado/run.sh prores wire prores-stripe-wide` to recreate the four-lane wide-input candidate with parallel IDCT passes and 128-byte host reads. `tests/run_prores_packed_pcie.sh work/fixture` runs the four-picture PCIe simulation with a prepared ProRes fixture and the Vivado simulator. Set `SCU200_PACKED_PCIE_REQUEST_BYTES=256` to reproduce the wider-request simulation. The host capture tool accepts `--pace-fps 60` to replay a reference playlist at 60 submissions per second while preserving its source metadata. [Wide path timing and rate measurements](../../../docs/scu200-streaming-prores.md#design-a-60-fps-datapath)

The `prores-stripe-dual` diagnostic uses two codec contexts and the existing PCIe queue. Pass two prepared fixtures to `tests/run_prores_packed_pcie.sh` to verify independent AV1 references through alternating packets and reused DMA descriptors. [Dual-stream build and replay](../../../docs/scu200-streaming-prores.md#alternating-stream-board-diagnostic)

The `prores-stripe-dual-striped` build uses four concurrent tagged 128-byte PCIe reads and delivers each paired submission to two decoder FIFOs. Run `vivado/run.sh prores route prores-stripe-dual-striped` to build it. Use `tests/prores_interleaved.py prepare` with `--stripe-pairs` to create a paired replay. Each completed job contains one AV1 picture from each stream. The verifier separates the streams and checks both against the independent reconstruction with libdav1d and libaom. [Paired replay and timing measurements](../../../docs/scu200-streaming-prores.md#tagged-dma-for-dual-4k60)

The `prores-stripe-four` build uses the same two pipelines with two reference histories per pipeline. Run `vivado/run.sh prores route prores-stripe-four`. Supply four prepared inputs to `tests/prores_interleaved.py prepare --stripe-pairs --weighted-stripes`, then pace at 60 paired jobs per second for 30 fps per output. [Four-stream build, simulation, and replay](../../../docs/scu200-streaming-prores.md#four-4k30-streams)

The December 6 ProRes route from the consolidated source produced a PDI with SHA-256 `8ff2dccefea48a6dc574c83d5232fd7f4533e8e2e22fed399b7822769e9cc934`. The routed design used 38,728 LUTs, 51,399 FFs, 94.5 BRAM tiles and 48 DSPs. Whole-image setup and hold slack were +0.080 ns and +0.010 ns. The 200 MHz codec domain had +0.110 ns setup slack. The CDC report flagged one critical crossing inside the MicroBlaze debug IP. The consolidated HEVC profile has wiring evidence.

On Geto, the rebuilt ProRes image completed the ordinary UHD *Tears of Steel* fixture over PCIe Gen4 ×4. A CPU-pinned, single-stream run passed the pacing gate across 18,000 pictures with 30.00010 fps after the first two pictures, −1.983 ms of steady backlog change, and 28.511 ms peak host submission lateness. Every picture was host-readable within the proposed 100 ms playout budget, with a maximum of 94.815 ms from scheduled release. It returned the same 62,257,561 AV1 bytes as the retained image and the first rebuilt run. Libdav1d and libaom verified every picture of that identical stream against the independent reconstruction model. The first rebuilt run had a 913 ms gap between host-observed completions and failed the submission-lateness gate.

On the 4.11 MB grain stress fixture, the rebuild sustained 23.139 fps over 120 pictures and fell short of the 30 fps cadence target. Both stock decoders verified all 558,910 bytes, which matched the retained control.

The [AVC hardware diagnostic](tests/codec-coverage/board/README.md) can run over standalone UART or as an optional read-only PCIe test in the codec shell.

Use `vivado/run.sh prores wire prores-avc-pcm-viewport` to recreate the ProRes-to-H.264 viewport block design. Change `wire` to `route` to implement it. The profile carries AVC Annex B bytes through the same queued PCIe transport and emits one 128×64 I_PCM IDR per accepted original packet. It uses on-chip viewport storage and LPDDR for compressed packet DMA. [AVC bring-up and timing gates](../../../docs/scu200-hardware-demo-plan.md#geto-bring-up-sequence)

Run `python3 tests/codec-coverage/prepare_avc_viewport.py INPUT.mov work/avc-fixture` to regenerate the three-packet fixture from the original MOV with FFmpeg available. Use `input.icpf` and `manifest.json` with the configured viewport image, then compare the capture against `reference.h264` and the independent `viewport.i420` reconstruction.

Use `vivado/run.sh prores wire prores-hevc-main-viewport` to recreate the ProRes-to-H.265 viewport block design. Change `wire` to `route` to implement it. The profile uses the same compressed packet transport and emits one 128×64 HEVC Main IDR with fixed QP26 and planar/DC intra coding. The build verifies a **187.5 MHz codec clock and 250 MHz PCIe clock**. Run `bash tests/run_hevc_viewport.sh` with Vivado XSim and FFmpeg to exercise the viewport interface with generated pictures, reject two malformed captures, and compare the exact Annex B bytes and decoded samples. [Native timing and output receipt](../../../benchmarks/scu200/quality-baselines.json)

## Full-picture H.264 and H.265 PCM

The `prores-avc-full-pcm` and `prores-hevc-full-pcm` images decode 3840×2160 ProRes LT, downscale to 1920×1080, and return one PCM access unit per picture. Both use row prefetch, 16-beat result reads, and 4 MiB result slots. Build and check a fresh route with the same Vivado environment as the other SCU200 images.

```sh
bash vivado/run.sh prores route prores-avc-full-pcm
bash vivado/run.sh prores route prores-hevc-full-pcm
python3 vivado/check_routed_reports.py ROUTED_BUILD/codec
```

Run the queued PCIe XSim regression with three original `packet-0.icpf` through `packet-2.icpf` inputs. The PCM oracle directory supplies `reference.annexb` from the matching three-frame capture and `reference.i420` from the aligned hardware scaler reconstruction. The runner checks the DMA fence and uses stock FFmpeg to compare all visible samples. The `qp26` default retains the existing prepared AVC oracle format.

```sh
bash tests/run_prores_avc_full_pcie.sh PACKET_DIR AVC_ORACLE work/avc-pcm h264-pcm
bash tests/run_prores_avc_full_pcie.sh PACKET_DIR HEVC_ORACLE work/hevc-pcm hevc-pcm
bash tests/run_compressed_result_bursts.sh work/result-bursts 3149855 24
```

After loading the timing-checked image on Geto, use `host/soak/verify_paced.py` to verify a 32 fps run without retaining the full PCM output. Pass the directory containing `input.icpf` and the codec manifest, the verified 135-picture golden capture directory, and its stream SHA-256. The tool records completions, input backlog, and misses at 100 ms. The [live soak notebook](host/soak/scu200-live-soak.ipynb) uses the pinned Geto image and fixture receipts with a live preview.

```sh
python3 host/soak/verify_paced.py h264 PLAYLIST_DIR GOLD_DIR GOLD_SHA256 work/avc-32fps 9600 32
python3 host/soak/verify_paced.py hevc PLAYLIST_DIR GOLD_DIR GOLD_SHA256 work/hevc-32fps 9600 32
```

Use the 135-frame Blackmagic clip and a common Lanczos reference to render the quad comparison and score each stream. Set `VMAF_BIN` to the libvmaf CLI if it is outside `PATH`. [Board utilization and cadence](../../../docs/scu200-hardware-demo-plan.md#routed-utilization-for-the-quad-demo)

```sh
bash tests/render_full_picture_quad.sh INPUT.mov REFERENCE.i420 AVC.h264 HEVC.hevc AV1.obu work/blackmagic-quad
```

## Replay on a configured board

Build the driver with the running kernel's headers and matching compiler.

```sh
make -C "/lib/modules/$(uname -r)/build" M="$PWD/host" W=1 modules
```

Load it on a lab host with the corresponding codec image and a configured SCU200 device node. Use a small closed UHD test playlist. For ProRes, supply a 10-bit 4:2:2 Standard MOV. For HEVC, supply raw Annex B Main 8-bit IDR/skip-P input with the restricted tools described in the [board report](../README.md). Stock decode and fixed-point scaling generate the picture oracle.

Set the manifest's `output_codec` to match the programmed image when capturing a non-AV1 stream. The host writes `capture.h264` for `h264`, `capture.hevc` for `hevc`, and `capture.obu` for `av1` or when the field is omitted. The output field selects the capture filename. The programmed image selects the encoder.

Check an H.264 or HEVC result against the independent planar I420 reconstruction with `python3 tests/verify_annexb_capture.py CAPTURE_DIR MANIFEST RECONSTRUCTION WIDTH HEIGHT`. The verifier checks the ordered DMA completions, Annex B access-unit boundaries, and exact stock FFmpeg reconstruction. A paced capture also reports maximum release-to-output latency and misses against the 100 ms budget.

```sh
python3 tests/prepare_capture.py prores sample.mov work/fixture
python3 host/capture.py "$SCU200_CODEC_DEVICE" work/fixture/input.bin \
  work/fixture/manifest.json work/capture --frames 120
python3 tests/check_hd.py work/fixture/scaled.nv12 work/capture/capture.obu \
  "$(python3 -c 'import json; print(len(json.load(open("work/fixture/manifest.json"))["access_units"]))')" \
  --spatial --spatial-exact --input-manifest work/fixture/manifest.json \
  --capture-dir work/capture --continuous-reference --report work/capture/verification.json
```

The driver and UAPI preserve their SPDX notices. [GPL-2.0 text](host/COPYING)
