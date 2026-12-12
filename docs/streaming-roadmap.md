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

## IMX477 low-bitrate camera track

December 2026 literature review for FPGA encode, low bitrate, and low latency from an IMX477. The priority judgments below are qualitative. The model run later in this section is a separate measurement on synthetic pictures. This track does not replace the qualification order above, and it does not reorder the ProRes-first custom IR. H.266/VVC remains in priority 5 for decode-first qualification.

| Priority | Architecture | Purpose |
| --- | --- | --- |
| 1 | Existing AV1, low delay | Immediate functional streaming. No lookahead and no frame reordering. |
| 2 | H.265 / HEVC | Phone and FPV goggle decode. |
| 3 | CCSDS 122.0-B-2 | Deterministic scientific and raw imaging. Intra-frame wavelet. |
| 4 | AV2 | Next open video codec after a low-delay measurement. Final v1.0.0 is dated 28 May 2026. |
| 5 | H.266 / VVC | Advanced compression research. Android 17 MediaCodec can extract VVC, and the vendor supplies the decoder. |

CCSDS 123.0-B-2 is a separate candidate: adaptive prediction with a bounded sample error, for multispectral and radiometric data. It is not a wavelet codec and it has no motion-compensated temporal coding.

1080p30 8-bit YUV 4:2:0 is 746.5 Mbps uncompressed. A 2 Mbps stream is about 373× and 8.33 KB per frame. CCSDS 122 codes each frame alone, so 1–2 Mbps continuous HD is a poor fit. AV2 and VVC can use frame-to-frame redundancy. On a 10 Mbps usable link, a 20 Mbps intra stream serializes in about 66.7 ms and cannot hold 30 FPS (33.3 ms/frame). A 2 Mbps inter stream serializes in about 6.7 ms. Encoding can overlap the send.

Published FPGA rates are not interchangeable. The 2020 space-grade result is a 9/7M DWT at 831 MS/s on an XQRKU060, two samples per clock, transform only. A 2026 spaceborne compression core reports 90.64 MS/s. 1080p30 Bayer is about 62.2 MS/s. AV2 has no verified published full-encoder FPGA utilization. The November 2026 VVC result is content-adaptive partitioning on a ZU7EV at 300 MHz: 2,888 LUTs, 4 DSPs, 8 URAMs, 757 mW. That is one subsystem.

Rate-distortion citations to keep attached to the ranking: AV2 v13 versus AV1 in random access, about 29.81% PSNR-YUV and 33.79% VMAF BD-rate (IEEE ICIP 2026). VVC versus HEVC in low-delay B, about 26.7–29.5% bitrate at about 7.5× software encode cost (IEEE 2021). Teng et al. 2024 compared low-delay AVM, the AV2 predecessor, with VVC; it does not rank finalized AV2. Random-access savings are not a low-delay FPGA result.

Phone decode, as of this review: H.264 and HEVC are widespread, AV1 is increasingly available from Android 10, VVC depends on a vendor Android 17 decoder, and AV2 and CCSDS need a custom receiver. A wavelet front-end that only guides quantization and activity for a standard AV1 or HEVC bitstream would keep the phone decoder. That hybrid is a research item, not a committed encoder.

Proposed controls before new RTL: IMX477, 720p and 1080p, 30 and 60 FPS, bitrates 0.5, 1, 2, 4, 8, 16, and 32 Mbps, YUV420 8-bit plus a RAW12 Bayer pass, lookahead and reordering off, packet loss 0%, 0.1%, 1%, and 5%. Report pixels per second per LUT beside PSNR, SSIM, and VMAF.

### Synthetic model, 11 December 2026

Modeled on 640×352 4:2:0, 8 frames, 30 fps. Scenes are an 8 px/frame pan, a still mosaic plus a moving rectangle, independent noise, and an exposure swing. Rates are bits per pixel scaled to 1080p30. The uncompressed anchor checks at 746.496 Mbps. Step 1 of the wavelet and of both predictors is lossless. AV2, VVC, and a conforming CCSDS encoder were not installed, so they have no rows. libx265 and libaom-av1 are real elementary streams. Their curves do not overlap the per-sample models, so this section states no BD-rate between them.

Exp-golomb codes a zero as one bit. One code per 4:2:0 sample therefore floors at 93.312 Mbps on the 1080p30 scale. The integer 5/3 wavelet (three levels, deadzone, same endpoint rule as the [5/3 kernel](../codecs/primitives/README.md)) and both pixel predictors stay above that floor at every step through 64. A bit-plane coder can spend less than one bit on a zero. That would lower the rate of a given quant step. It would not raise that step's PSNR. The 16×16 mean path has 2,640 symbols per frame and does reach 1–12 Mbps.

| Scene | Method | What the model did |
| --- | --- | --- |
| Pan | 5/3 wavelet | Lossless at 398 Mbps. Step 64 is 102 Mbps, 15.93 dB Y, max absolute error 139. |
| Pan | Predict, intra | Lossless at 335 Mbps. Step 64 is 111 Mbps, 25.03 dB Y. Max absolute error is half the step at every step. |
| Pan | Predict, zero motion | Lossless at 910 Mbps. Step 64 is 194 Mbps, 23.27 dB Y. Global motion makes zero motion cost more than intra. |
| Pan | 16×16 means | Lossy at step 1: 11.75 Mbps, 19.29 dB Y. Zero-motion means at step 32: 2.08 Mbps, 18.83 dB Y. |
| Object | Predict, zero motion | Lossless at 146 Mbps against 340 Mbps intra. The still background is the gain. |
| Object | 16×16 means | Step 1 is 11.60 Mbps, 13.11 dB Y. Zero-motion means hold 13.11 dB at 2.34 Mbps. The rectangle is smaller than the block. |
| Noise | Predict, either mode | Lossless near 844–858 Mbps. A new noise field has nothing to copy. |
| Noise | 16×16 means | The block average removes most of the pixel noise: 19.60 dB Y at 11.25 Mbps, and 19.59 dB at 1.90 Mbps with zero-motion means. |
| Exposure | Predict, zero motion | Lossless at 790 Mbps against 335 Mbps intra. A gain change is not zero motion. |
| Exposure | 16×16 means | Step 1 is 11.51 Mbps, 14.09 dB Y. Quality barely moves until the quantizer is very coarse. |

Mean-fill quality on this source stays near 19 dB Y for the pan and the noise, 14 dB Y for the exposure swing, and 13 dB Y for the moving rectangle. The quantizer is not the limiter.

Low-delay software, same pictures, actual file size scaled the same way. Targets were the local rates that match 2, 5, and 10 Mbps at 1080p30. Eight frames, so the keyframe dominates. libx265 used ultrafast, zerolatency, and no B frames. libaom-av1 used realtime, cpu-used 8, and lag 0.

| Scene | Encoder | Actual Mbps at the 2 Mbps target | Y dB | YUV dB |
| --- | --- | ---: | ---: | ---: |
| Pan | HEVC | 9.58 | 31.54 | 31.11 |
| Pan | AV1 | 5.39 | 31.03 | 31.38 |
| Object | HEVC | 11.20 | 29.60 | 29.70 |
| Object | AV1 | 5.26 | 34.60 | 34.51 |
| Noise | HEVC | 12.66 | 21.27 | 23.08 |
| Noise | AV1 | 18.54 | 23.09 | 23.07 |

On the pan, the 5 and 10 Mbps targets landed at 14.64 and 24.80 Mbps for HEVC (34.72 and 39.87 dB Y) and at 7.32 and 8.64 Mbps for AV1 (36.42 and 40.05 dB Y). On the rectangle, AV1 stayed at 6.85 and 8.24 Mbps (40.94 and 45.40 dB Y) while HEVC landed at 13.74 and 23.09 Mbps. On noise, rate control did not hold: HEVC reached 30.82 Mbps and AV1 reached 66.37 Mbps at the highest target. Where AV1 did hold a mid-single-digit rate, it is well above the 13–19 dB Y ceiling of the 16×16 mean front end.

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
