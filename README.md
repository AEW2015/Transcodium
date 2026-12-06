# Transcodium

| Tc |
| :---: |
| **Transcodium** |
| The Element of Transcoding. |

**Any Codec. Any FPGA. Optimized for Each.**

Transcodium is an open-source framework for building application-specific FPGA video encoders, decoders, and transcoders. It shares codec contracts, host interfaces, reference models, and tests across targets. Each hardware implementation can use the arithmetic, memories, clocking, and I/O of its FPGA and board.

The first development target is **ProRes 422 on the Arria 10 HawkEye**, progressing from a verified decoder to an encoder and a ProRes-to-ProRes round trip. ProRes 4444, AVC/H.264, HEVC/H.265, and AV1 are separate codec milestones. The Agilex 5 Modular ES and AMD SCU200 provide on-board references for compressed input, downscaling and AV1 output.

## Current evidence

| Capability | Status | Scope |
| --- | --- | --- |
| HawkEye board support | **Hardware tested** | Pinned reference projects for clocking, DDR4, SFP+ and PCIe Gen3 ×8. Physical DMA payload integrity and video acceleration are open. |
| Agilex 5 ES HEVC → AV1 | **Hardware tested** | One UHD → HD stream. The 18,000-picture synthetic PIO replay averaged 30.000001 steady fps with nine late frames. The 600-picture staged DMA replay met all deadlines. [Timing traces and capture](benchmarks/agilex5/README.md) |
| Agilex 5 ES ProRes 422 Standard → AV1 | **Hardware tested** | Two six-picture camera-derived segments returned 11,093 and 11,676 AV1 bytes. Both stock AV1 decoders matched. Sustained ProRes cadence is open. [Board inventory](boards/agilex5/README.md) |
| Agilex 5 HEVC fractional-motion tensor | **Hardware tested** | Three resident filters retired 2,286 paired luma windows with zero mismatches. Scalar and native-model regressions are included. [RTL and IP generation](rtl/vendor/agilex5/README.md) |
| SCU200 HEVC → AV1 | **Hardware tested** | One 3840×2160p30 to 1920×1080p30 stream on separate natural-color HEVC Main IDR and restricted IDR/skip-P builds. Each sustained 18,000 pictures. |
| SCU200 ProRes 422 Standard → AV1 | **Hardware tested** | Same geometry and cadence on a separate FPGA image. The ordinary 2.08 MB Tears of Steel pair sustained 18,000 pictures at 30 FPS. The 4.11 MB grain pair reached 23.153 FPS in a short paced run. |
| SCU200 raw NV12 1080p → 720p AV1 | **Simulated and routed out of context** | Exact joined RTL replay and a 200 MHz scaler-wrapper route. Native PCIe integration is open. |
| General codec coverage | **Planned** | Broader HEVC and AV1 modes, AVC input/output, HEVC output, AV1 input, ProRes encoding, and other ProRes profiles. |
| Two independent ProRes → AV1 streams on HawkEye | **Simulated** | Shared encoder and memory-service policies tested on two short, independently scored streams. [Paced traces](benchmarks/hawkeye/README.md) |
| Physical multi-stream, 60 or 120 FPS per stream, M.2 | **Planned** | Qualify cadence, quality and memory contention on evaluation boards before choosing a PCB or FPGA for a product. |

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
| Agilex 5 E-Series 065B Modular ES | Altera Agilex 5 | Restricted HEVC and ProRes to AV1, Bank 2B DDR and native tensor DSP validation |
| AMD SCU200 Rev B | Spartan UltraScale+ | Compact compressed-to-compressed prototype |
| AMD VEK385 | Versal AI Edge Gen 2 | NoC, heterogeneous processing and higher bandwidth |
| Lattice Avant-E Evaluation Board | Lattice Avant-AT-E | Power and arithmetic-packing exploration |

See exact device and board configurations in the [platform survey](docs/platforms.md).

```bash
git clone --recurse-submodules https://github.com/AEW2015/Transcodium.git
cd Transcodium
```

For an existing clone, use `git submodule update --init --recursive`. The [HawkEye board submodule](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/49d37093b6e02e3611ddf518ebff62ae66f8ff28/README.md) has Quartus preparation and replay instructions. The [Agilex 5 guide](boards/agilex5/README.md) includes the Quartus project, Linux PIO client and capture checks. To generate the hardware fixture’s AV1 bytes in a clean checkout, use the [joined Verilator replay](loadouts/agilex5-hevc-av1/README.md). The SCU200 build inventory records results from the existing lab workspace. Its historical build commands require that workspace and the Vivado environment.

## Development roadmap

1. **Bring up HawkEye video transport.** Verify host DMA payload integrity on a VFIO-capable host, complete PCIe constraints, measure DDR service, and establish one bounded compressed-packet interface.
2. **Implement ProRes 422 decode and encode.** Reference and verify parser, entropy, inverse transform and color planes. Close a 1080p single-stream loadout, then qualify UHD30 and compare reconstruction and quality with software. Treat LT, Proxy, HQ, 4444 and alpha as independent profile work.
3. **Extend the SCU200 prototype.** Keep the verified 30 FPS runs as controls. Improve AV1 quality at matched bitrate, finish unrestricted inputs in steps, close the large-packet ProRes gap, and put the fractional scaler on native DMA.
4. **Carry measured algorithm improvements across targets.** Replay the Agilex HEVC reference-refill and paired ProRes coefficient kernels against each target's fixtures, then compare routed clock, resource use and end-to-end cadence on the same workload. [Agilex algorithm evidence](benchmarks/agilex5/README.md#rtl-experiments)
5. **Add delivery codec coverage.** Qualify each AVC, HEVC and AV1 input/output direction separately. Use the same software oracles, frame interfaces and measurement boundaries across boards.
6. **Measure two streams and higher cadences.** Report each stream under concurrent load and qualify 30, 60 and 120 FPS as separate operating points. Measure CPU, power, latency and quality at the required rate.
7. **Decide the physical accelerator.** Use simulation and integrated board results to size FPGA resources, memory and PCIe. Compare power, thermal margin, tooling and cost per qualified stream before selecting any M.2 PCB configuration.

## Repository layout

| Path | Purpose |
| --- | --- |
| [`boards/arria10-hawkeye-20g-48/`](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/49d37093b6e02e3611ddf518ebff62ae66f8ff28/README.md) | Pinned HawkEye board submodule |
| [`boards/agilex5/`](boards/agilex5/README.md) · [`benchmarks/agilex5/`](benchmarks/agilex5/README.md) | Modular ES board, archived hardware captures, per-frame timing and offline verification |
| [`boards/scu200/`](boards/scu200/README.md) | SCU200 build inventory, measured evidence and replay paths |
| [`benchmarks/scu200/`](benchmarks/scu200/README.md) | SCU200 cadence and decoder verification records |
| [`docs/`](docs/architecture.md) | Architecture, platform survey and literature review starter |
| [`codecs/prores/`](codecs/prores/README.md) · [`codecs/hevc/reference-window/`](codecs/hevc/reference-window/README.md) | Portable coefficient decoding and AXI reference-window RTL with independent regressions |
| [`rtl/vendor/agilex5/`](rtl/vendor/agilex5/README.md) | HEVC fractional-motion scalar and tensor DSP implementations, native IP recipe and simulation |
| [`loadouts/agilex5-hevc-av1/`](loadouts/agilex5-hevc-av1/README.md) | Executable compressed HEVC → downscale → AV1 RTL replay |
| [`benchmarks/hawkeye/`](benchmarks/hawkeye/README.md) | Single- and dual-stream ProRes scheduling experiments in simulation |
| Future `devices/`, `host/`, `verification/`, `tools/` | Device descriptions, build profiles, Linux integration, tests and build automation |

See [contribution and evidence requirements](CONTRIBUTING.md) and [standards, software and papers](docs/references.md).

## License

Original Transcodium files are licensed under [0BSD](LICENSE). Submodules, vendor IP, external tools, test media, and reused source are governed by their own terms. Track upstream licenses and review applicable codec and patent terms for the intended use and distribution. [0BSD summary](https://choosealicense.com/licenses/0bsd/) · [AOM patent license](https://aomedia.org/license/patent-license/)
