# Transcodium

## SCU200 Rev B · Drone 3

[Hardware results and build instructions](boards/scu200/source/camera/imx477/ports/dual/playback/DRONE3.md) · [Pilot and Event reference](boards/scu200/source/camera/imx477/ports/dual/playback/profiles/README.md) · [LPDDR5 replay notebook](boards/scu200/source/camera/imx477/camera-drone-lpddr.ipynb) · [Routed resources and timing](boards/scu200/source/camera/imx477/ports/dual/playback/hw/DRONE3-ROUTED.md)

Drone 3 feeds the same 1080p30 pictures from LPDDR5 to **AV1 Event** for recording and **AV2 Pilot** for the flight feed. Both encoders keep prediction storage on chip. The complete replay image uses 41,315 LUTs, 43,121 registers, 157.5 BRAM36 equivalents, **zero UltraRAM** and 137 DSPs. Both paths met timing at 187.5 MHz.

The SCU200 returned all 8,703 pairs across four complete flights. AV1 averaged 15.27 Mb/s and 85.41 VMAF. AV2 averaged 11.38 Mb/s and 78.14 VMAF. The [reference tests](boards/scu200/source/camera/imx477/ports/dual/playback/profiles/README.md) cover both profiles on each codec, including switching in simulation. The hardware pairing stays fixed for the entire run.

Use a full Git checkout for the pinned RTL revisions. The separate cam8 build handles live J31 camera input.

## Camera designs

**Compare both encoders on one camera.** [Record 20 seconds of paired AV1 and AV2 video](boards/scu200/source/camera/imx477/camera-av1-av2-low-latency.ipynb) · [Live graphs](boards/scu200/source/camera/imx477/camera-av1-av2-live.ipynb) · [Build the SCU200 cam8 image](boards/scu200/source/camera/imx477/ports/dual/README.md) · [Bitrate variation](docs/av-bitrate.md)

The dual SCU200 design feeds each J31 camera word to both hardware
encoders. The notebook shows synchronized decoded video, Mb/s, VMAF,
sensor fps and score lag. Use cam8 for this comparison and cam7 for
the single AV2 notebooks.

**AV2 adaptive prototype.** On 1,800 recorded J31 hand-motion frames,
the [adaptive RTL](docs/av2-adaptive.md) cut the mean rate from **3.743 to
2.152 Mb/s** and the highest 30-frame rate from **5.614 to 3.281 Mb/s**.
Every decoded pixel matched detail. Mean VMAF was 95.986, with a minimum
of 90.091. Both Vivado builds routed at 187.5 MHz with unchanged BRAM
use. These are replay and route results. The last physical bench run
used detail. [Open the offline comparison](boards/scu200/source/camera/imx477/camera-av2-adaptive-review.ipynb)
or build `adaptive` for dual cam8 and `adaptive45` for standalone SU45P.
High-contrast synthetic input still overflows the camera FIFO.

**AV2 detail profile.** Use `detail` for dual cam8 on the SCU200 and
`detail45` for standalone SU45P. On the four hand sweeps used for
tuning, the [detail encoder](docs/av2-detail.md) reduced the largest
packet from 72,250 to 65,186 bytes. The number of 30-frame windows
above 5.5 Mb/s fell from 19 to 1. All 1,800 replayed pictures scored
above 90 VMAF. The [offline notebook](boards/scu200/source/camera/imx477/camera-av2-burst-review.ipynb)
shows every packet and quality score. Check for **AV2 detail** in
the live viewer. **MAX** tracks the largest packet for each codec.

On the [SCU200 bench](docs/av2-detail.md#live-scu200-results), both
streams decoded at 30.004 fps with no missing IDs in the final
900-frame live run. All 1,070 independently scored AV2 pictures
exceeded 90 VMAF across the chart, high-gain and transition tests.
The VMAF NEG check favored AV1 on these four recordings.

**Earlier AV2 burst control.** On three J31 hand sweeps the
[burst profile](docs/av2-burst.md) lowered the mean rate from 4.188
to 3.893 Mb/s and reduced one-second windows above 5.5 Mb/s from
48 to 12. All 1,500 replayed frames scored above 90 VMAF. On an
independent 300-frame recording, both versions scored above 90 on
298 frames. The live notebook shows the current rate and session
peak over 30 frames alongside VMAF. On the physical SCU200, all
1,070 pairs arrived at 30.004 fps with no missing IDs. AV2 exceeded
90 VMAF on 1,069 frames. Explore the [recordings offline](boards/scu200/source/camera/imx477/camera-av2-burst-review.ipynb).

**Earlier AV2 motion profile.** The [motion profile](docs/av2-motion.md) reduced
the peak 30-frame bitrate on three recorded IMX477 hand sweeps from
7.62–7.97 to 5.70–5.83 Mb/s. Mean AV2 VMAF was 95.77–96.50.
On the SCU200, the live notebook displayed both decodes on all 900
frames at 30.004 fps. The separate 500-frame chart test measured
0.828 Mb/s and 95.550 VMAF for AV2. The
[test recordings and synthetic generator](docs/av2-motion-inputs.md)
cover motion, occlusion, fast pans and exposure changes.

On the earlier Q80 cam8 image, both encoders ran together at 30.004 fps.
Across 500 shared chart frames AV1 scored 93.472 VMAF at 2.809 Mb/s
and AV2 scored 95.351 at 0.829 Mb/s. The [hardware report](boards/scu200/source/camera/imx477/ports/dual/README.md#final-scu200-cam8-image)
also covers the two sub-90 transition pictures, VMAF NEG and excluded
runs.

## Featured example · IMX477 to AV2 without external memory

[Build and run](boards/scu200/source/camera/imx477/ports/av2/README.md) · [Live video, Mb/s and VMAF](boards/scu200/source/camera/imx477/camera-av2-live-vmaf.ipynb) · [Live AV2](boards/scu200/source/camera/imx477/camera-av2-low-latency.ipynb) · [Paired VMAF](boards/scu200/source/camera/imx477/camera-paired-su45-av2.ipynb) · [AV1 comparison](docs/av2-quality-replay.md) · [Literature and sizing](docs/av2-review.md)

The J31 camera feeds a **1080p30 AV2 encoder** with a single on-chip
keyframe reference. The FPGA sends tile bytes before the final row
arrives. The processor adds headers and handles transport. The SCU200
Rev B diagnostic also copies the exact encoder input for verification.

```mermaid
flowchart LR
    Sensor["IMX477 · J31<br/>Two-lane RAW12"] --> ISP["CSI-2 and ISP<br/>8-bit I420"]
    ISP --> Means["64-row strip<br/>Luma DCT and chroma means"]
    Means --> Pred["Intra DC or zero motion<br/>Q80 · up to 35 AC terms"]
    Pred <--> Key[("126 KiB<br/>Compressed key")]
    Pred --> Tile["AV2 syntax<br/>Range encoder"]
    Tile -->|SU45P| Pins["8-bit tile port"] --> CPU["Header and packet"]
    Tile -->|SCU200| DMA["cam7 · paired DMA"]
    ISP -. Matched input .-> DMA
    DMA -->|Gen3 ×4| Host["AVM playback<br/>and VMAF"]
```

**SCU200 hardware** scored **95.277 mean VMAF at 0.827 Mb/s** on 500
consecutive J31 chart frames at 30.004 fps with zero missing IDs.
The lowest per-frame score was 94.767. The [board report](docs/av2-hardware.md)
includes the controlled transitions, timing and comparison on this take.

On the [original 500 chart frames](docs/av2-quality-replay.md), the AV2
RTL replay achieved **95.537 VMAF at 0.827 Mb/s**. Adaptive AV1 hardware
measured **93.448 at 2.739 Mb/s** on that input. The selected AV2
setting slightly strengthens high-energy coefficients. The chart advantage
in standard VMAF reverses on VMAF NEG. On the 500-frame motion clip,
AV2 used 2.66% more bytes and scored 0.446 points below AV1.

**Standalone SU45P** routed at 187.5 MHz using 8,333 LUTs, 8,750 FFs,
64 of 72 BRAM36s and 50 DSPs. Physical SU45P testing remains open.
The [RTL tests](docs/av2-rtl.md) include a full-band noise case that
overloads the camera FIFO and requires recovery on the next key.

## AV1 baseline · SCU200 IMX477 without external memory on SU45P

The J31 camera on an AMD SCU200 Rev B lets us test the **1080p30 AV1 encoder**
routed for the **Spartan UltraScale+ SU45P**. Both designs use on-chip strips
and an 88 KiB compressed reference. Neither needs LPDDR. The SU45P streams
one tile per picture to a processor that adds AV1 headers. The SCU200 adds
a PCIe path for comparing each decoded picture with the exact encoder input.

```mermaid
flowchart LR
    Camera["IMX477<br/>1080p30 RAW12"]
    subgraph Common["Shared camera and encoder RTL"]
        ISP["Two-lane CSI-2<br/>Demosaic and I420"]
        Strips["On-chip strips"]
        Encoder["Single-tile AV1<br/>Q80 · adaptive refresh"]
        Cache[("88 KiB<br/>keyframe reference")]
        ISP --> Strips --> Encoder
        Encoder <--> Cache
    end
    Camera --> ISP
    Encoder -->|SU45P| Pins["8-bit tile output"] --> CPU["Processor<br/>AV1 headers"]
    Encoder -->|SCU200| Pair["Paired PCIe DMA"]
    ISP -. Exact input .-> Pair
    Pair -->|Gen3 ×4| Host["Live AV1 or<br/>paired VMAF"]
```

**SU45P routed at 187.5 MHz** with 17,049 LUTs, 56.5 of 72 BRAM tiles
and 79 DSPs. Physical testing used the SCU200. Across 500 consecutive
J31 chart frames it delivered **30.004 fps, 2.739 Mb/s and 93.448 VMAF**.
The adaptive encoder used 6.04% fewer AV1 bytes than the fixed-cutoff
software model on the same input. Savings depend on the scene.

[Build and run](boards/scu200/source/camera/imx477/README.md) · [SU45P design and measurements](boards/scu200/source/camera/imx477/ports/su45/README.md) · [Low-latency stream](boards/scu200/source/camera/imx477/camera-av1-low-latency.ipynb) · [Paired camera and VMAF](boards/scu200/source/camera/imx477/camera-paired-su45-experiments.ipynb)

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
