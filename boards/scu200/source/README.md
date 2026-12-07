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

## Recreate the board project

Use Vivado 2026.2 with the SCU200 Rev B preset `xilinx.com:scu200_p:part0:1.1` and the MicroBlaze V preset example. Supply the authorized Rev B endpoint XDC for the PCIe reference clock and PERST. The Tcl regenerates AMD IP locally from the installed catalog. A local license can be mounted via `VIVADO_LICENSE_PATH`, or passed through with `XILINXD_LICENSE_FILE`. Set `FPGA_HOST_NETWORK=1` if the license uses the host NIC or a floating server.

```sh
export VIVADO_HOST_PATH=/path/to/2026.2/Vivado
export SCU200_PCIE_BOARD_XDC=/path/to/rev-b-endpoint.xdc

vivado/run.sh prores wire
vivado/run.sh hevc wire
# Replace wire with route to run synthesis, implementation and timing checks.
```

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

## Replay on a configured board

Build the driver with the running kernel's headers and matching compiler.

```sh
make -C "/lib/modules/$(uname -r)/build" M="$PWD/host" W=1 modules
```

Load it on a lab host with the corresponding codec image and a configured SCU200 device node. Use a small closed UHD test playlist. For ProRes, supply a 10-bit 4:2:2 Standard MOV. For HEVC, supply raw Annex B Main 8-bit IDR/skip-P input with the restricted tools described in the [board report](../README.md). Stock decode and fixed-point scaling generate the picture oracle.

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
