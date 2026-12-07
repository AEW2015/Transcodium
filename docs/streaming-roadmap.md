# Codec and streaming qualification priorities

## Priority order

| Priority | Targets | First evidence to collect |
| --- | --- | --- |
| 0 | Existing ProRes 422, AVC, HEVC, AV1 routes | Reproduce SCU200 single- and multistream controls. Use Agilex 5, HawkEye and Avant-E as additional controls. Compare AV1 quality at matched bitrate before optimizing more FPS. Exercise both RAM and disk sinks. |
| 1 | RTP/UDP, MPEG-TS, RTSP, SRT, RTMP, HLS, MPEG-DASH, WebRTC | Verify portable RTL framing with independent byte vectors. Replay compatible FPGA captures through software endpoints, then measure receive cadence, CPU, egress bitrate and concurrency. |
| 2 | QOI, JPEG, MJPEG, JPEG-LS, USB UVC, GigE Vision | Start with exact QOI/JPEG-LS reconstruction, JPEG quality versus bitrate, and sustained MJPEG. Qualify one real UVC camera and one GigE Vision camera before claiming device interoperability. |
| 3 | ST 2110-20, JPEG XS, ST 2110-22, NDI | Start with raw and JPEG XS RTP media paths. Add endpoint interoperability, PTP and traffic-shaping tests for ST 2110. Test discovery and receive cadence with a real NDI sender and record the runtime version. |
| 4 | JPEG 2000, Motion JPEG 2000, JPEG XL, PNG, WebP, DNxHD, DNxHR, CineForm, FFV1, HuffYUV, UT Video, VC-2 | Establish a software encode/decode control for each direction and profile. Use repeated stills only for overhead checks. Use varied frames for throughput and content-dependent quality. |
| 5 | MPEG-1, MPEG-2, MPEG-4 Part 2, H.263, VP8, VP9, VC-1, H.266/VVC, LCEVC | Qualify decode first where input demand or tooling favors it. For LCEVC, score the base and enhanced paths independently at the same total bitrate and record base codec and decoder versions. |

SCU200 is the first hardware control because it has independently decoded AVC/HEVC/ProRes/AV1 evidence across its branches and the strongest multistream record for ProRes → AV1. Agilex 5 and HawkEye provide independent PCIe and codec comparisons. Avant-E is a candidate for bounded intra-frame pipelines after the camera replay issues are resolved. VEK385 remains a proposed AVC/HEVC/AV1 target in this review.

## Review of remote branch heads

The review used the seven GitHub branch heads below, refreshed on December 7, 2026.
Ahead and behind counts are relative to `main` at `6d5f0a0`.

| Branch and head | Behind / ahead | Relevant evidence |
| --- | --- | --- |
| [main · 6d5f0a0](https://github.com/AEW2015/Transcodium/tree/6d5f0a0c8a3668e7fbbe89c57b8f41f4401c36e4) | 0 / 0 | SCU200 one-stream UHD30 → HD30 HEVC and ProRes controls. Grain-heavy ProRes reached 23.153 FPS. Agilex 5 HEVC → AV1 averaged 30 FPS over 18,000 pictures with nine missed deadlines via PIO. |
| [feat/agilex5-codec-kernels · 284101f](https://github.com/AEW2015/Transcodium/tree/284101ff8f1484f5e4a7d31c260a120ba442d761) | 5 / 0 | Ancestor containing shared Quartus/replay source, codec kernels, and PCIe integration. |
| [hawkeye-hardware-plan · 7208680](https://github.com/AEW2015/Transcodium/tree/7208680763ae1f0034117bac403315ca72912259) | 1 / 125 | Native and diagnostic ProRes, AVC, HEVC and AV1. The P9 HEVC octet model delivered 32.05 FPS with two matching decoders. The ProRes → AV1 V4 routed image still has setup violations and its 24,000-picture board gate is open. |
| [lattice · 5fe8442](https://github.com/AEW2015/Transcodium/tree/5fe84424e7585f9d38f58c40fb0101850a9de19c) | 0 / 22 | The corrected Avant-E ProRes → AV1 diagnostic matched 27 outputs and both decoders on the board. The burst FT601 model met the 30 FPS service budget on all 24 camera fixtures. Physical cadence and routing must be rechecked for the burst profile. |
| [scu200-fpga-transcode-architectures · 6b1e430](https://github.com/AEW2015/Transcodium/tree/6b1e430b54b2456a7527865dcdab995ea99c9de7) | 0 / 12 | ProRes → restricted AV1 sustained two independent streams at 60 FPS for 30 minutes and four at 30 FPS for 60 minutes with a RAM sink. The four-stream hour on a synchronous disk sink averaged 30 FPS per stream with 3,384–3,394 misses per stream against 100 ms. |
| [scu200-hardware-plan · a1a49ba](https://github.com/AEW2015/Transcodium/tree/a1a49ba64a8500d2524d84d37b612ec99255ea96) | 1 / 7 | Rebuilt ProRes 4K30 evidence and separate AVC diagnostics including UART hardware work and PCIe full-shell synthesis. |
| [scu200-source-review · 58a7d4d](https://github.com/AEW2015/Transcodium/tree/58a7d4d7683a0cf72eb44655beb04bfaee5032ad) | 2 / 0 | Ancestor containing SCU200 capture and AV1 verification work. |

`main` is the base for the [portable Verilator prototypes](../streaming/README.md). The diverged board branches supply comparison data and capture inputs. SCU200's AV1 quality and HawkEye's PCM bitrate and declared-level limits warrant explicit gates alongside decode success.

The refreshed HawkEye V4 fit uses 69,376 ALMs, 229 M20Ks and 129 DSPs.
Worst setup slack remains −0.349 ns. The restricted DC AV1 model averages
6.34 VMAF on the high-detail fixture at 1.43 Mb/s. Its matching decoders
verify reconstruction agreement, and the low source-relative score keeps
spatial quality a priority. [V4 timing](https://github.com/AEW2015/Transcodium/blob/7208680763ae1f0034117bac403315ca72912259/benchmarks/hawkeye/prores-av1-1080-native-readback-verify-v4-fit.json) · [V4 quality](https://github.com/AEW2015/Transcodium/blob/7208680763ae1f0034117bac403315ca72912259/benchmarks/hawkeye/prores-av1-1080-native-high-detail-model-quality.json)

The recorded Avant-E camera board run delivered 10.97 FPS over its existing
FT601 path. The burst model completed its 24 camera pictures in 3.10–3.30
million cycles per picture in full-output-drain mode at the 100 MHz reference.
That comparison prioritizes physical ingress and egress when the board work
resumes. [Avant-E replay and timing evidence](https://github.com/AEW2015/Transcodium/blob/5fe84424e7585f9d38f58c40fb0101850a9de19c/boards/avant-e/quality-rtl-results.json)

The [format evidence index](../benchmarks/streaming/README.md) tracks coverage and remaining gaps for every listed codec and transport.

## Comparison measurements

| Axis | Record |
| --- | --- |
| Performance | Time acquisition, queue/DMA, codec, packetization, first decoded frame and drain independently. Report host CPU, memory, aggregate bitrate, and latency p50/p95/p99/max at measured boundaries. For hardware, add resource utilization, achieved clock and power. |
| Quality | Normalize raster, crop, pixel format, range and color metadata. Use exact decoded pixel hashes for lossless routes and for transport of an unchanged elementary stream. For lossy routes, report per-plane PSNR, SSIM and VMAF where appropriate at matched bitrate, plus per-scene lower tails. |
| Frame rate | Record offered FPS, delivered FPS from receive timestamps, frame counts, drops, deadline misses and backlog. Run paced 30/60/120 FPS as distinct operating points and unpaced runs for throughput. |
| Multiple streams | Use 1, 2 and 4 independent sources with distinct content and verify frame identity per stream. Record per-stream and aggregate rates, contention, tail latency and drain. Find the highest stream count that meets every stream's declared gate. |

Use deterministic synthetic inputs for smoke checks and legally usable motion, grain and camera holdouts for quality and endurance. Separate transport-preservation checks from source-relative codec quality. Record dimensions, FPS, duration, threads, profiles, versions, input hashes, pacing, sink and host/FPGA configuration with each run.
