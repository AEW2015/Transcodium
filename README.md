# Transcodium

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

## Codec methods

Each row is one method, the job it is for, and the FPGA cost this tree can actually name. Resource counts say whether they are generic synthesis, simulated cycles at an assumed clock, an integrated routed image, or hardware measured. Published FPGA papers stay in the [camera track](docs/streaming-roadmap.md#imx477-low-bitrate-camera-track). The [format index](benchmarks/streaming/README.md) covers the wider codec list.

| Method | Use case | FPGA complexity |
| --- | --- | --- |
| ProRes 422 | Mezzanine ingest and a ProRes round trip. First HawkEye target. SCU200 already runs UHD to HD. | Integrated routed SCU200 images, including PCIe and LPDDR, use 35,685 to 38,747 LUTs. Codec setup slack at 200 MHz is positive on those images. The portable frame decoder is 37,136 LUT6 in generic synthesis and 35.51 FPS in simulation at an assumed 200 MHz on two UHD pictures. |
| Restricted AV1, 16×16 means | Low-delay output a phone can decode from Android 10. Shared back end for ProRes and HEVC front ends. No lookahead on the camera track. | Portable encoder core: generic synthesis 5,412 LUT6 and 929 flip-flops. Simulated 105.18 FPS at an assumed 200 MHz on six 1080p pictures, at 28.36 dB PSNR, 0.934 SSIM, and 13.58 VMAF on that fixture. The 16×16 average sets the quality ceiling. Full partition search, a loop filter, and practical rate control are open. |
| HEVC Main, restricted IDR and skip-P | Phone and FPV goggle decode. | Integrated routed SCU200 read32 image: 70,125 LUTs, 61,478 flip-flops, 144.5 of 192 BRAM tiles, 87 DSPs, +0.003 ns codec setup slack at 200 MHz. The count includes PCIe and LPDDR. A 70K LUT figure is the whole image. |
| AVC I_PCM | Widest decoder reach when the link is not the limit. Diagnostic path. A real low-bitrate AVC stream still needs CAVLC or CABAC, which cannot skip the AC coefficients. | Generic synthesis: 156 LUT6 encode, 169 LUT6 decode. Simulated about 55 FPS at an assumed 200 MHz on six 1080p pictures. Hardware-measured SCU200 AVC routes are diagnostics, not this PCM core's bitrate. |
| CCSDS 122, integer 5/3 wavelet | Deterministic scientific and raw intra frames. The receiver is custom. | Transform kernel only. Generic synthesis: 329 LUT6 and 86 flip-flops forward, 264 LUT6 and 73 flip-flops inverse. Simulated 1,040,040 cycles per 1080p luma axis, 192.30 FPS at an assumed 200 MHz, one axis. Code-block, quantization, entropy, and the bitstream are open. A published 831 MS/s figure is a different 9/7M transform, not this encoder. |
| CCSDS 123 predictor | Multispectral and radiometric samples with a hard error bound. No motion compensation. | No RTL in this tree. One causal pixel loop is a few adders and a clip. The adaptive entropy coder is the open cost, so there is no LUT number yet. |
| AV2 | Next open delivery codec, after a low-delay measurement on this workload. Final spec v1.0.0 is dated 28 May 2026. A phone needs a custom receiver. | No AV2 encoder in this tree, and no published full-encoder FPGA utilization to cite. The tool search is at least AV1-class. Random-access BD-rate papers are not an FPGA result. |
| H.266 / VVC | Highest-compression research. Decode-first on the qualification list. Playback needs a vendor Android 17 decoder. | No encoder RTL here. A November 2026 partitioning block on a ZU7EV is 2,888 LUTs, 4 DSPs, and 8 URAMs at 300 MHz. That number is one subsystem. The software matched-rate control in this repo is a separate fixture. |
| Wavelet-guided AV1 or HEVC | Research. The 5/3 analysis steers a standard bitstream so the phone decoder stays unchanged. | Reuses the 329 LUT6 lift and the existing encoder. The combined system has no measurement. |

A synthetic 640×352, 8-frame model of the wavelet, the bounded predictor, and the 16×16 means is written up on the camera track. Under exp-golomb, a zero symbol is one bit, so one code per sample floors at 93.3 Mbps on the 1080p30 scale. The wavelet and the pixel predictor stay above that floor. The mean path reaches about 1–12 Mbps and, on that source, tops out near 13–19 dB Y because the block average is the loss. Low-delay libaom-av1 and libx265 are sharper where rate control held, and both missed a 2 Mbps-equivalent target on eight frames. AV2, VVC, and a conforming CCSDS bitstream were not encoded in that run.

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

The [codec and streaming priorities](docs/streaming-roadmap.md) incorporate
the seven-branch review. The [format benchmark report](benchmarks/streaming/README.md)
tracks codec and transport coverage, projected FPS, generic resource counts,
and reconstruction checks. The [portable Verilator guide](streaming/README.md)
covers transport framing and concurrent replay.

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
