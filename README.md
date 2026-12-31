# Transcodium

## HawkEye H.265 R1761 · v0.1.0-beta.3

[Engineering prerelease](https://github.com/AEW2015/Transcodium/releases/tag/v0.1.0-beta.3) · [FPGA, driver and Python source](loadouts/hawkeye/r1761/) · [Hardware results and limitations](loadouts/hawkeye/r1761/results/README.md)

R1761 measured 287.14 FPS on a mixed replay of preloaded 4K ProRes 422 LT over Gen3 ×1. Use only the R1761 pairing on a prepared test host. Independent cold repetition and sustained qualification are pending.

## Earlier V11d hardware beta

The earlier beta contains **Trial 111 V11d** for the HawkEye Arria 10 card. The FPGA encodes the approved ProRes samples as 1080p HEVC over PCIe Gen3 ×1. A prepared Linux host handles file checks, AAC audio and MP4 packaging.

[Download the beta](https://github.com/AEW2015/Transcodium/releases/tag/v0.1.0-beta.2) · [Run the notebook or Python API](loadouts/hawkeye/beta/README.md) · [Host requirements](loadouts/hawkeye/beta/OPERATOR.md) · [FPGA project](loadouts/hawkeye/beta/fpga) · [Test results](loadouts/hawkeye/beta/RESULTS.md)

For a one-time SRAM load, use [Quartus Programmer, openFPGALoader or a compatible SVF player](loadouts/hawkeye/beta/PROGRAMMING.md). The Python API uses the resident image across jobs.

## Project overview

| Tc |
| :---: |
| **Transcodium** |
| The Element of Transcoding. |

**Any Codec. Any FPGA. Optimized for Each.**

Transcodium is an open-source framework for building application-specific FPGA video encoders, decoders, and transcoders. It shares codec contracts, host interfaces, reference models, and tests across targets. Each hardware implementation can use the arithmetic, memories, clocking, and I/O of its FPGA and board.

The first HawkEye deployment target is **ProRes 422 Standard → AV1** at UHD40 input and 1080p40 output. The Agilex 5 Modular ES and SCU200 runs provide board reference points for compressed input, scaling, and AV1 output. ProRes encoding and a ProRes-to-ProRes round trip remain distinct codec milestones. [Development roadmap](docs/roadmap.md)

## Current evidence

| Capability | Status | Scope |
| --- | --- | --- |
| HawkEye board support | **Hardware tested** | Pinned reference projects for clocking, DDR4, SFP+ and PCIe Gen3 ×8. Physical DMA payload integrity remains open. |
| HawkEye ProRes 422 Standard → AV1 | **Hardware diagnostic passed** | Six held-out UHD camera pictures matched all 11,676 expected AV1 bytes through BAR0. The integrated image has setup timing violations. [Capture and timing evidence](benchmarks/hawkeye/README.md) |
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

1. **HawkEye.** Close timing and qualify bulk PCIe transfers and partial reconfiguration. Demonstrate all nine routes at 32 fps for 1080p output and verify 1440p output on each route. Benchmark UHD output feasibility for ProRes → AV1 and HEVC → AV1. [Hardware demo plan](docs/hawkeye-hardware-demo-plan.md)
2. **Agilex 5 Modular ES.** Extend the zero-late staged HEVC DMA run to the endurance length and apply the same pacing and exact-output checks to ProRes camera and high-detail clips.
3. **SCU200.** Qualify routed images from the imported source against the historical board controls. Close the large-packet ProRes and matched-rate AV1 quality gaps.

The [development roadmap](docs/roadmap.md) records the baseline and acceptance criteria for each target.

## Repository layout

| Path | Purpose |
| --- | --- |
| [`boards/arria10-hawkeye-20g-48/`](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/49d37093b6e02e3611ddf518ebff62ae66f8ff28/README.md) | Pinned HawkEye board submodule |
| [`boards/scu200/`](boards/scu200/README.md) | SCU200 RTL, tests, build inventory and measured evidence |
| [`benchmarks/scu200/`](benchmarks/scu200/README.md) | SCU200 cadence and decoder verification records |
| [`docs/`](docs/architecture.md) | Architecture, platform survey, development roadmap and literature review |
| [Agilex 5 codec board and host](boards/agilex5/README.md) | Modular ES board integration, PCIe PIO client and capture instructions |
| [HEVC reference window](codecs/hevc/reference-window/README.md) · [ProRes coefficients](codecs/prores/README.md) | AXI refill and entropy decoder regressions |
| [Agilex 5 tensor DSP](rtl/vendor/agilex5/README.md) | HEVC interpolation kernels, simulation and native DSP IP generation |
| Future `devices/`, `host/`, `verification/`, `tools/` | Device descriptions, build profiles, Linux integration, tests and build automation |

See [contribution and evidence requirements](CONTRIBUTING.md) and [standards, software and papers](docs/references.md).

## License

Original Transcodium files are licensed under [0BSD](LICENSE) where they have no separate license identifier. The SCU200 Linux driver and UAPI retain their existing license notices. [SCU200 driver license](boards/scu200/source/host/COPYING) Submodules, vendor IP, external tools, test media, and reused source are governed by their own terms. Track upstream licenses and review applicable codec and patent terms for the intended use and distribution. [0BSD summary](https://choosealicense.com/licenses/0bsd/) · [AOM patent license](https://aomedia.org/license/patent-license/)
