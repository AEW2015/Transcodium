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

Every candidate codec is listed here. Transports (RTP, MPEG-TS, RTSP, SRT, RTMP, HLS, MPEG-DASH, WebRTC, UVC, GigE Vision, ST 2110, NDI) stay on the [qualification roadmap](docs/streaming-roadmap.md). Reproduction commands and the raw reports stay in the [format index](benchmarks/streaming/README.md).

A LUT6 or flip-flop count is generic synthesis of the portable core. An FPS figure is Verilator cycles at an assumed 200 MHz, one stream, at the row's fixture. An integrated SCU200 count includes PCIe and LPDDR. A software-only row has no codec RTL yet, so it has no LUT number.

| Method | Use case | FPGA complexity |
| --- | --- | --- |
| ProRes 422 | Mezzanine ingest and a ProRes round trip. First HawkEye target. SCU200 already runs UHD to HD. | Integrated routed images use 35,685 to 38,747 LUTs, with positive codec setup slack at 200 MHz. Portable frame decoder: 37,136 LUT6, 3,384 flip-flops, simulated 35.51 FPS on two UHD pictures. |
| H.264 / AVC | Widest phone and browser decode. The low-bitrate parser is still open because CAVLC and CABAC cannot skip AC. | I_PCM only. Generic synthesis 156 LUT6 encode and 169 LUT6 decode, about 55 FPS on six 1080p pictures, exact samples, about 756 Mb/s. Software matched-rate control: 901 kb/s, mean VMAF 83.09 on the 960×540 fixture. |
| H.265 / HEVC | Phone and FPV goggle decode. Restricted Main IDR and skip-P are the hardware route. | Integrated read32 image: 70,125 LUTs, 61,478 flip-flops, 144.5 of 192 BRAM, 87 DSPs, +0.003 ns codec setup slack at 200 MHz. That is the whole image. Software matched-rate control: 859 kb/s, mean VMAF 83.77. |
| AV1, restricted 16×16 means | Low-delay output a phone can decode from Android 10. Shared back end for the ProRes and HEVC front ends. | Portable encoder: 5,412 LUT6, 929 flip-flops, 556,416 logical memory bits, simulated 105.18 FPS on six 1080p pictures. That fixture scored 28.36 dB PSNR, 0.934 SSIM, 13.58 VMAF, about 1.17 Mb/s. Full partition search, the loop filter, and practical rate control are open. Software libaom on the separate matched-rate fixture: 856 kb/s, mean VMAF 83.93. |
| JPEG | Intra stills and a simple preview. Wide software decode. | Grayscale baseline encoder: 4,811 LUT6, 2,242 flip-flops, simulated 21.51 FPS at quant step 4, 49.87 dB PSNR, 0.999393 SSIM. Color 4:2:0 is a software control. |
| MJPEG | Motion JPEG as a sequence of baseline pictures. Same decoder as JPEG. | Same grayscale encoder and the same synthesis result. The portable core concatenates JPEG images. |
| JPEG-LS | Lossless medical and scientific stills. | Grayscale NEAR=0 encoder: 2,236 LUT6, 202 flip-flops, simulated 24.11 FPS, exact on the chart. The software control is exact RGB. |
| JPEG 2000 | Reversible archival and mezzanine stills. | Integer 5/3 lift only: 329 LUT6 and 86 flip-flops forward, 264 LUT6 and 73 flip-flops inverse. One 1080p luma axis is 1,040,040 cycles, 192.30 FPS. Code-block, quantization, and the bitstream are open. Software control is OpenJPEG reversible RGB. |
| Motion JPEG 2000 | JPEG 2000 as a video track. | Same 5/3 kernel. The `mjp2` wrapper and stream RTL are open. |
| JPEG XS | Constant-rate, low-latency contribution, including ST 2110-22. | Same 5/3 kernel, plus a verified ST 2110-22 payload replay. The encoder RTL is open. Software control is SVT-JPEG-XS, 8-bit 4:2:2 at 4 bits per pixel. |
| JPEG XL | Modern stills, exact or lossy. | Software control only. Portable codec RTL is open. |
| PNG | Exact screenshots and overlays. A still format, not a video codec. | 1,317 LUT6, 277 flip-flops, simulated 14.79 FPS on a 1080p RGB chart, exact. |
| WebP | Web stills, lossy 4:2:0 or exact RGBA. | Software control only. Portable codec RTL is open. |
| QOI | Exact RGB screenshots and overlays. Small encoder, custom receiver. | 3,074 LUT6, 2,223 flip-flops. Simulated 96.30 FPS on a 1080p gradient and 19.31 FPS on noise. Exact reconstruction. |
| DNxHD | Avid 1080p mezzanine. The software control is DNxHD 145, 8-bit 4:2:2. | Portable codec RTL is open. |
| DNxHR | Avid mezzanine above 1080p. The software control is DNxHR HQ, 8-bit 4:2:2. | Portable codec RTL is open. |
| CineForm | Wavelet mezzanine. The software control is 10-bit 4:2:2. | Portable codec RTL is open. It does not yet use the measured 5/3 kernel as a bitstream. |
| FFV1 | Lossless archival. The software control is version 3 with a slice CRC. | Portable codec RTL is open. |
| HuffYUV | Lossless capture into an AVI file. | 1,476 LUT6, 173 flip-flops, simulated 192.90 FPS on 1080p 4:2:2, exact. |
| UT Video | Lossless capture. The host assembles the AVI frame. | 1,350 LUT6, 123 flip-flops, simulated 192.90 FPS on 1080p 4:2:2, exact. |
| VC-2 | SMPTE wavelet contribution. The software control is a lossy 10-bit 4:2:2 profile. | Portable wavelet RTL is open. The measured 5/3 lift is a related transform, not a VC-2 stream. |
| MPEG-1 | Legacy elementary-stream decode. | Software control only. Portable codec RTL is open. |
| MPEG-2 | Legacy broadcast decode. | Software control only. On the matched-rate fixture it met tolerance at 1,800 kb/s and missed it at 450 and 900 kb/s. RTL is open. |
| MPEG-4 Part 2 | Legacy software decode. | Same matched-rate pattern as MPEG-2: in tolerance at 1,800 kb/s, outside it at 450 and 900. RTL is open. |
| H.263 | Legacy conferencing at CIF. | Software control only. Portable codec RTL is open. |
| VP8 | Browser realtime. | Software libvpx control: 910 kb/s, mean VMAF 81.90 on the 960×540 fixture. Portable codec RTL is open. |
| VP9 | Browser realtime at higher efficiency than VP8. | Software libvpx-vp9 control: 878 kb/s, mean VMAF 86.85. Portable codec RTL is open. |
| VC-1 | Legacy WMV decode. | Decode-only Advanced Profile software control on four FATE vectors. Portable codec RTL is open. |
| H.266 / VVC | Highest-compression research. Decode first. Playback needs a vendor Android 17 decoder. | No encoder RTL. Software VVenC control: 877 kb/s, mean VMAF 88.03 on the 960×540 fixture. A published partitioning block is 2,888 LUTs, 4 DSPs, and 8 URAMs at 300 MHz on a ZU7EV. That is one subsystem. |
| LCEVC | Enhancement layer on a base codec, scored separately from the base. | AVC-plus-LCEVC software control at 1, 2, and 4 streams. Enhancement RTL is open. That clip has no aligned original, so it has no PSNR. |
| CCSDS 122, integer 5/3 | Deterministic scientific and raw intra frames. Custom receiver. | The same 329 / 264 LUT6 lift as JPEG 2000. Entropy and the CCSDS bitstream are open. A published 831 MS/s result is a different 9/7M transform. |
| CCSDS 123 predictor | Multispectral samples with a hard per-sample error bound. No motion compensation. | No RTL. The datapath is a causal pixel loop. The adaptive entropy coder is the open cost, so there is no LUT number. |
| AV2 | Next open delivery codec after a low-delay measurement. Final spec v1.0.0 is dated 28 May 2026. Custom receiver today. | No encoder in this tree, and no published full-encoder FPGA utilization. Random-access BD-rate papers are not an FPGA result. |
| Wavelet-guided AV1 or HEVC | Research. The 5/3 analysis steers a standard bitstream so the phone decoder stays unchanged. | Reuses the 329 LUT6 lift and the existing encoder. The combined system has no measurement. |

A synthetic 640×352, 8-frame model of the wavelet, the bounded predictor, and the 16×16 means is on the [camera track](docs/streaming-roadmap.md#imx477-low-bitrate-camera-track). Under exp-golomb, one code per sample floors at 93.3 Mbps on the 1080p30 scale, so the wavelet and the pixel predictor stay above that floor. The mean path reaches about 1–12 Mbps and tops out near 13–19 dB Y on that source. Low-delay libaom-av1 and libx265 are sharper where rate control held, and both missed a 2 Mbps-equivalent target on eight frames.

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
