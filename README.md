# Transcodium

## Featured example · SCU200 IMX477 camera to FPGA AV1

The IMX477 camera connects to J31 on the AMD SCU200 Rev B. The FPGA takes the
1080p30 Bayer stream, converts it to **8-bit I420**, and encodes it as **AV1**
at a fixed base quantizer index of 80. The host receives the compressed stream and
the exact I420 frames fed to the encoder, so the notebook can show them
side by side and measure compression quality.

```mermaid
flowchart LR
    Camera["IMX477<br/>1080p30 Bayer"]
    subgraph Board["AMD SCU200 Rev B"]
        ISP["MIPI CSI-2 RX<br/>Debayer and color conversion"]
        Pixels["I420 frame capture"]
        Memory[("Off-chip LPDDR5X<br/>Source and reference frames")]
        Encoder["Two-tile AV1 encoder<br/>Prediction, DCT, quantization, entropy"]
        Raw["Raw I420<br/>Burst reader"]
        DMA["Paired PCIe DMA"]
        ISP --> Pixels --> Memory
        Memory --> Encoder
        Encoder -. Reconstructed reference .-> Memory
        Memory --> Raw
        Encoder -->|Native AV1| DMA
        Raw -->|Exact encoder input| DMA
    end
    Camera --> ISP
    DMA -->|Gen3 ×4| Host["Linux + Jupyter<br/>Side-by-side playback and VMAF"]
```

The raw frame transfer overlaps encoding. Each PCIe result contains the I420
frame, its AV1 packet, and metadata with the sensor frame ID and timestamp.
The host uses libdav1d to decode the FPGA's AV1 output for preview and VMAF.

On Geto, the SCU200 delivered **36,121 consecutive pairs at 29.99 fps** in
a 20-minute test, moving **97.42 MB/s** over PCIe. A separate 120-frame
calibration-chart clip scored **92.91 mean VMAF** against the matching I420
input. The routed design used **84.02% of available LUTs**.

[Build and run the camera example](boards/scu200/source/camera/imx477/README.md) · [Open the paired notebook](boards/scu200/source/camera/imx477/camera-paired-fpga-av1.ipynb)

## About Transcodium

| Tc |
| :---: |
| **Transcodium** |
| The Element of Transcoding. |

**Any Codec. Any FPGA. Optimized for Each.**

Transcodium is an open-source framework for building application-specific FPGA video encoders, decoders, and transcoders. It shares codec contracts, host interfaces, reference models, and tests across targets. Each hardware implementation can use the arithmetic, memories, clocking, and I/O of its FPGA and board.

The first development target is **ProRes 422 on the Arria 10 HawkEye**, progressing from a verified decoder to an encoder and a ProRes-to-ProRes round trip. ProRes 4444, AVC/H.264, HEVC/H.265, and AV1 are separate codec milestones. The existing AMD SCU200 lab work provides an on-board reference for compressed input, downscaling, and AV1 output.

## Current evidence

| Capability | Status | Scope |
| --- | --- | --- |
| HawkEye board support | **Hardware tested** | Pinned reference projects for clocking, DDR4, SFP+ and PCIe Gen3 ×8. Physical DMA payload integrity and video acceleration are open. |
| Agilex 5 Modular ES, HEVC → AV1 | **Hardware tested** | A synthetic UHD → HD stream averaged 30 fps over 18,000 pictures via PIO. Nine pictures missed their deadlines. All 600 met their deadlines in the separate staged DMA run. [Measurements and fixture](benchmarks/agilex5/README.md) |
| Agilex 5 Modular ES, ProRes 422 Standard → AV1 | **Hardware tested** | Two six-picture segments produced 11,093 and 11,676 bytes. Both AV1 decoders verified the pictures. Sustained frame rate remains unmeasured. [Board guide](boards/agilex5/README.md) |
| SCU200 HEVC → AV1 | **Hardware tested** | One 3840×2160p30 to 1920×1080p30 stream on separate natural-color HEVC Main IDR and restricted IDR/skip-P builds. Each sustained 18,000 pictures. |
| SCU200 ProRes 422 Standard → AV1 | **Hardware tested** | Same geometry and cadence on a separate FPGA image. The ordinary 2.08 MB Tears of Steel pair sustained 18,000 pictures at 30 FPS. The 4.11 MB grain pair reached 23.153 FPS in a short paced run. |
| SCU200 raw NV12 1080p → 720p AV1 | **Simulated and routed out of context** | Exact joined RTL replay and a 200 MHz scaler-wrapper route. Native PCIe integration is open. |
| General codec coverage | **Planned** | Broader HEVC and AV1 modes, AVC input/output, HEVC output, AV1 input, ProRes encoding, and other ProRes profiles. |
| Two independent streams, 60 or 120 FPS, M.2 | **Planned** | Qualify cadence, quality, and memory contention on evaluation boards before choosing a PCB or FPGA for a product. |

The SCU200 hardware results use restricted input fixtures and a restricted AV1 encoder. Standard AV1 decoders verified reconstruction. One matched-rate quality test showed a large gap to software AV1. The board report records exact operating points and where each result came from. [SCU200 builds](boards/scu200/README.md) · [HawkEye bench evidence](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/49d37093b6e02e3611ddf518ebff62ae66f8ff28/evidence/VALIDATION.md)

## From workload to FPGA

A **loadout** defines a board, a device, and a workload contract. It specifies input and output codec tools and profiles, picture sizes and rates, bit depth and chroma, bitrate and quality, concurrent streams, latency, buffers, clock and resource budgets, external-memory service, host and video interfaces, and power and thermal limits. Each loadout names the metric it optimizes.

| Example loadout | Architecture emphasis |
| --- | --- |
| ProRes 422 → ProRes 422 | Slice-parallel entropy and pipelined transforms. Preserve declared chroma, sample precision and range. |
| ProRes → AVC or HEVC | Share ProRes ingest and pixel processing. Select the delivery codec's prediction, reconstruction, loop filters and entropy engine. |
| ProRes or HEVC UHD → 1080p AV1 | Stream into the downscaler and budget local reference storage, AV1 syntax and memory service together. |
| Two independent 1080p streams | Isolate reference, entropy, rate-control, timestamps and queue state. Share only engines with measured capacity. |
| Low-latency live | Use a bounded low-delay GOP, small queues and streaming filters. Measure latency percentiles under backpressure. |
| Offline high quality | Spend more cycles on mode search, reference choices and rate control. Compare bitrate–quality curves. |
| Resource-constrained | Bound profiles and search, share time-multiplexed arithmetic, and use BRAM line buffers where possible. |
| High-throughput multi-channel | Use banks and lanes for independent work. Measure worst-case contention and sustained throughput per channel. |

```mermaid
flowchart LR
    Host["Host: demux, controls, timestamps"] --> In["Compressed input queue and DMA"]
    In --> Dec["Codec parser, entropy and reconstruction"]
    Dec --> Scale["Device-local chroma, color and scaling"]
    Scale --> Enc["Prediction, transform, reconstruction and entropy"]
    Enc --> Out["Compressed output queue and DMA"]
    Out --> Mux["Host: mux and delivery"]
    Dec <-->|"decode references"| Mem["On-chip buffers and external memory"]
    Enc <-->|"encode references"| Mem
```

Start with compile-time profiles, lane counts and buffer widths. Use runtime controls for supported parameters. Compare separate images, runtime-configurable engines, and partial reconfiguration once area, timing, switching cost, and state handling can be measured. [Architecture and algorithm options](docs/architecture.md)

## Boards

| Board | FPGA family | Project focus |
| --- | --- | --- |
| Gidel HawkEye-20G-48 | Altera Arria 10 GX | First ProRes loadout and PCIe board bring-up |
| Agilex 5 E-Series 065B Modular | Altera Agilex 5 | Restricted HEVC and ProRes to AV1 on the Modular ES, plus a separate HEVC tensor DSP filter |
| AMD SCU200 Rev B | Spartan UltraScale+ | Compact compressed-to-compressed prototype |
| AMD VEK385 | Versal AI Edge Gen 2 | NoC, heterogeneous processing and higher bandwidth |
| Lattice Avant-E Evaluation Board | Lattice Avant-AT-E | Power and arithmetic-packing exploration |

See exact device and board configurations in the [platform survey](docs/platforms.md).

```bash
git clone --recurse-submodules https://github.com/AEW2015/Transcodium.git
cd Transcodium
```

For an existing clone, use `git submodule update --init --recursive`. The [HawkEye board submodule](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/49d37093b6e02e3611ddf518ebff62ae66f8ff28/README.md) has Quartus preparation and replay instructions. The SCU200 source tree includes both codec profiles, shared RTL, a Linux capture tool and tests with generated fixtures. [SCU200 source and reproduction](boards/scu200/source/README.md)

The Agilex 5 guide covers Quartus project recreation and Linux capture. The joined Verilator replay uses the board codec RTL and compares its output with the checked-in capture. [Quartus project](boards/agilex5/quartus/README.md) · [RTL replay](loadouts/agilex5-hevc-av1/README.md)

## Development roadmap

1. **Bring up HawkEye video transport.** Verify host DMA payload integrity on a VFIO-capable host, complete PCIe constraints, measure DDR service, and establish one bounded compressed-packet interface.
2. **Implement ProRes 422 decode and encode.** Reference and verify parser, entropy, inverse transform and color planes. Close a 1080p single-stream loadout, then qualify UHD30 and compare reconstruction and quality with software. Treat LT, Proxy, HQ, 4444 and alpha as independent profile work.
3. **Extend the SCU200 prototype.** Keep the verified 30 FPS runs as controls. Improve AV1 quality at matched bitrate, finish unrestricted inputs in steps, close the large-packet ProRes gap, and put the fractional scaler on native DMA.
4. **Add delivery codec coverage.** Qualify each AVC, HEVC and AV1 input/output direction separately. Use the same software oracles, frame interfaces and measurement boundaries across boards.
5. **Measure two streams and higher cadences.** Report each stream under concurrent load and qualify 30, 60 and 120 FPS as separate operating points. Measure CPU, power, latency and quality at the required rate.
6. **Decide the physical accelerator.** Use simulation and integrated board results to size FPGA resources, memory and PCIe. Compare power, thermal margin, tooling and cost per qualified stream before selecting any M.2 PCB configuration.

## Repository layout

| Path | Purpose |
| --- | --- |
| [`boards/arria10-hawkeye-20g-48/`](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/49d37093b6e02e3611ddf518ebff62ae66f8ff28/README.md) | Pinned HawkEye board submodule |
| [`boards/scu200/`](boards/scu200/README.md) | SCU200 RTL, tests, build inventory and measured evidence |
| [`benchmarks/scu200/`](benchmarks/scu200/README.md) | SCU200 cadence and decoder verification records |
| [`docs/`](docs/architecture.md) | Architecture, platform survey and literature review starter |
| [Agilex 5 codec board and host](boards/agilex5/README.md) | Modular ES board integration, PCIe PIO client and capture instructions |
| [HEVC reference window](codecs/hevc/reference-window/README.md) · [ProRes coefficients](codecs/prores/README.md) | AXI refill and entropy decoder regressions |
| [Agilex 5 tensor DSP](rtl/vendor/agilex5/README.md) | HEVC interpolation kernels, simulation and native DSP IP generation |
| Future `devices/`, `host/`, `verification/`, `tools/` | Device descriptions, build profiles, Linux integration, tests and build automation |

See [contribution and evidence requirements](CONTRIBUTING.md) and [standards, software and papers](docs/references.md).

## License

Original Transcodium files are licensed under [0BSD](LICENSE) where they have no separate license identifier. The SCU200 Linux driver and UAPI retain their existing license notices. [SCU200 driver license](boards/scu200/source/host/COPYING) Submodules, vendor IP, external tools, test media, and reused source are governed by their own terms. Track upstream licenses and review applicable codec and patent terms for the intended use and distribution. [0BSD summary](https://choosealicense.com/licenses/0bsd/) · [AOM patent license](https://aomedia.org/license/patent-license/)
