# Codec and streaming format evidence

This index covers the candidate list in the [qualification roadmap](../../docs/streaming-roadmap.md).
The table distinguishes a software codec control, a portable RTL codec or
framer, and a previously measured board route. Those results answer different
questions about syntax, decoded quality, and deployable throughput.

## Portable RTL benchmark summary

FPS uses measured Verilator cycles and an assumed 200 MHz clock. The figures
are for one stream at each row's stated operating point. LUT6 and flip-flop
counts come from generic synthesis. Each linked report records how memories
were treated during mapping, the logical storage, and the modeled I/O boundary.

| Tested RTL configuration | Picture and conditions | Projected FPS | LUT6 | Flip-flops | Independent reconstruction |
| --- | --- | ---: | ---: | ---: | --- |
| [QOI encoder](prototype-benchmarks.json), overlapping output | 1080p RGB gradient | 96.30 | 3,074 | 2,223 | Exact |
| [JPEG/MJPEG encoder](jpeg-rtl.json), 8 MAC lanes | 1080p grayscale chart, quantization step 4 | 21.51 | 4,811 | 2,242 | 49.87 dB PSNR, 0.999393 SSIM |
| [JPEG-LS encoder](jpegls-rtl.json), NEAR=0 | 1080p grayscale chart | 24.11 | 2,236 | 202 | Exact |
| [PNG encoder](png-rtl.json), Sub filter and distance-one matches | 1080p RGB chart | 14.79 | 1,317 | 277 | Exact |
| [HuffYUV encoder](huffyuv-rtl.json), short-delta table | 1080p 4:2:2 chart | 192.90 | 1,476 | 173 | Exact |
| [UT Video slice encoder](ut-video-rtl.json), short-delta table | 1080p 4:2:2 chart, host assembles frame | 192.90 | 1,350 | 123 | Exact |
| [AVC PCM encoder](native-codec-controls.json) | Six 1080p pictures | 55.01 | 156 | 35 | Exact |
| [AVC PCM decoder](native-codec-controls.json) | Six 1080p pictures | 55.02 | 169 | 38 | Exact |
| [Restricted AV1 encoder](native-codec-controls.json), block means with LAST | Six 1080p pictures | 105.18 | 5,412 | 929 | 28.36 dB PSNR, 0.934 SSIM, 13.58 VMAF |
| [ProRes decoder](prores-frame-rtl.json), overlapping reads | Two UHD 10-bit 4:2:2 pictures, eight-cycle read latency and stalls | 35.51 | 37,136 | 3,384 | Exact against the FFmpeg reconstruction |

Image content and stalls change throughput. The same QOI variant reached
19.31 FPS on 1080p RGBA noise and 14.48 FPS with stalls on that fixture.
Exact encoder rows compare against source samples. ProRes separately scores
reconstruction against the source before software encoding. Lower-level kernels
and multi-stream egress tests retain their own workload and cycle boundaries.

## Codec controls

The [software control report](codec-controls.json) records encoder and
decoder timings, file bitrate at an assumed 30 FPS, normalized reconstruction
hashes, PSNR, and SSIM. The controls use synthetic motion and lane-specific
hues. Most profiles use 352×288. The DNxHD control uses 1920×1080. Source
normalization is performed before encoding, in the declared pixel format.

The 1-, 2-, and 4-stream cases run independent jobs. Each case reports the
median and all three measured aggregate throughput trials. Timings include
process startup and file I/O. These are unpaced CPU measurements on short
fixtures, and their trial spread reflects host and I/O variability.
Rate and quality vary with the profile, source sampling and
encoder choices, so compare the numbers within their declared operating point.
The lossless rows require identical normalized samples. Lossy rows use pooled
PSNR and the frame-level fifth percentile, plus mean SSIM. Use the
[Agilex 5 archive](agilex5-quality.json) for a worked example of VMAF and
two-decoder reconstruction verification on a real board output. The
[matched-size AV1 comparison](../agilex5/matched-av1-quality.json) scores the
same archived FPGA output and a libaom encode within 3.12% of its bitrate.

| Target | Software control covered | Portable RTL or board evidence |
| --- | --- | --- |
| JPEG | Baseline lossy 4:2:0 stills | [Baseline grayscale encoder](../../codecs/jpeg/README.md), independent decode and resource measurements |
| MJPEG | AVI with baseline 4:2:0 JPEG pictures | [Grayscale concatenated JPEG images](../../codecs/jpeg/README.md), independent decode and resource measurements |
| JPEG-LS | Exact RGB over a still sequence | [8-bit lossless grayscale RTL](../../codecs/jpeg-ls/README.md), independent decode and resource measurements |
| JPEG 2000 | Reversible RGB stills with OpenJPEG | [Bit-exact 5/3 lifting kernel](../../codecs/primitives/README.md), code-block and stream RTL open |
| Motion JPEG 2000 | JPEG 2000 video track with an `mjp2` brand and sample entry | Shared 5/3 lifting kernel, code-block and stream RTL open |
| JPEG XS | SVT reference encode and decode using 8-bit 4:2:2 at 4 bpp | Shared 5/3 lifting kernel and verified ST 2110-22 payload replay |
| JPEG XL | Exact RGB and a lossy RGB control | Portable codec RTL open |
| PNG | Exact 8-bit RGB | [Grayscale/RGB/RGBA PNG RTL](../../codecs/png/README.md), exact external decode and generic synthesis |
| WebP | Lossy 4:2:0 and exact RGBA controls | Portable codec RTL open |
| QOI | Exact RGB | Portable RGB/RGBA encoder, 1080p benchmarks, independent decoded hashes |
| ProRes | ProRes 422 Standard | [UHD frame decoder replay](prores-frame-rtl.json), exact stock reconstruction, memory-latency and resource sweep |
| DNxHD | 1080p DNxHD 145, 8-bit 4:2:2 | Portable codec RTL open |
| DNxHR | DNxHR HQ, 8-bit 4:2:2 | Portable codec RTL open |
| CineForm | 10-bit 4:2:2 | Portable wavelet codec RTL open |
| FFV1 | Exact, version 3 with slice CRC | Portable codec RTL open |
| HuffYUV | Exact 4:2:2 | [8-bit 4:2:2 portable encoder](../../codecs/huffyuv/README.md), independent AVI decode and resource measurements |
| UT Video | Exact 4:2:2 | [ULY2 slice encoder](../../codecs/ut-video/README.md), independent AVI decode and resource measurements |
| VC-2 | Lossy 10-bit 4:2:2 profile | Portable wavelet codec RTL open |
| MPEG-1 | MPEG-1 Video elementary stream | Portable codec RTL open |
| MPEG-2 | MPEG-2 Video elementary stream | Portable codec RTL open |
| MPEG-4 Part 2 | FFmpeg MPEG-4 encode and decode | Portable codec RTL open |
| H.263 | CIF H.263 elementary stream | Portable codec RTL open |
| H.264 / AVC | libx264 control | [AVC PCM Verilator replay](native-codec-controls.json) reused the independent SCU200 diagnostic cores |
| H.265 / HEVC | libx265 control | Restricted Main-profile routes and [UHD reference-cache RTL sweep](hevc-reference-rtl.json) |
| H.266 / VVC | VVenC Main 10 elementary stream decoded by FFmpeg | Portable codec RTL open |
| VP8 | libvpx realtime control | Portable codec RTL open |
| VP9 | libvpx-vp9 realtime control | Portable codec RTL open |
| AV1 | libaom control | [Restricted AV1 Verilator replay](native-codec-controls.json) decoded by dav1d and libaom |
| VC-1 | Decode-only Advanced Profile FATE vectors under 1, 2 and 4 lanes | Portable codec RTL open |
| LCEVC | [Base and enhanced AVC decode control](lcevc-control.json) with 1, 2, and 4 streams | Enhancement RTL and matched-rate quality gate open |

The VVC control uses elementary framing. During fixture qualification,
this FFmpeg 7.1.1 build decoded all 12 encoder-output pictures from the
elementary stream and five pictures from its short MP4 control. The
report uses the elementary path that preserved frame count.

### Reproduce

Use Python 3.11 or later and an FFmpeg build that includes libopenjpeg,
libjxl, libwebp, libvvenc, libvpx, libaom, x264 and x265. Build the two
JPEG XS applications from [SVT-JPEG-XS v0.10.0](https://github.com/OpenVisualCloud/SVT-JPEG-XS/releases/tag/v0.10.0).
The VC-1 inputs are `SA00040.vc1`, `SA00050.vc1`, `SA10091.vc1`, and
`SA10143.vc1`, in that order from the [FFmpeg FATE suite](https://fate-suite.ffmpeg.org/vc1/).
The media files are retrieved separately. The report records their SHA-256
hashes and decoded frame hashes. Run from the repository root with each
input pathname resolved on your host.

```sh
python3 benchmarks/streaming/codec_controls.py --ffmpeg ffmpeg \
  --jpeg-xs-encoder SvtJpegxsEncApp --jpeg-xs-decoder SvtJpegxsDecApp \
  --vc1-input SA00040.vc1 --vc1-input SA00050.vc1 \
  --vc1-input SA10091.vc1 --vc1-input SA10143.vc1 \
  --frames 12 --repetitions 3 --streams 1 2 4 --output codec-controls.json
```

Add `--format` one or more times to isolate profiles. Missing tools or
external fixtures produce explicit availability rows. A decoder error,
wrong frame count or changed lossless sample fails the run.

### Matched-rate software quality

The [rate sweep](matched-rate.json) records achieved compressed video rates,
source and reconstruction hashes, per-plane PSNR, SSIM and VMAF for eight
inter-frame encoders. It encodes the same 960×540, 30 FPS sequence with a
motion scene and a harder seeded texture scene. PSNR and SSIM are scored at
the coded dimensions. Both VMAF inputs are scaled to 1920×1080 with bicubic
filtering and scored with `vmaf_v0.6.1`. The report includes each frame,
scene means, fifth percentiles, and every rate attempt.

| Software control | Achieved kb/s for 900 kb/s target | Mean VMAF | VMAF fifth percentile |
| --- | ---: | ---: | ---: |
| AVC | 901 | 83.09 | 79.92 |
| HEVC | 859 | 83.77 | 80.32 |
| VVC | 877 | 88.03 | 81.64 |
| VP8 | 910 | 81.90 | 75.60 |
| VP9 | 878 | 86.85 | 83.61 |
| AV1 | 856 | 83.93 | 81.55 |

The six rows met the ±5% bitrate tolerance at all three targets. MPEG-2
and MPEG-4 Part 2 met the tolerance at 1,800 kb/s. Their 450 and 900 kb/s
attempts are flagged outside tolerance. These results apply to the declared
presets and synthetic fixture. The binary versions and coded packet sizes
are recorded in the JSON.

```sh
python3 benchmarks/streaming/matched_rate.py --ffmpeg ffmpeg --ffprobe ffprobe \
  --rate-attempts 6 --output matched-rate.json
```

### Existing AVC and AV1 RTL

The [native codec report](native-codec-controls.json) reuses the SCU200 codec
cores in Verilator with generic sample interfaces. The AVC I_PCM encode and
decode compare against an independent fixture and FFmpeg. AV1 reconstructions
agree between dav1d and libaom. The same per-lane bitstreams were verified in
1, 2 and 4 concurrent host simulations with six 1080p frames per lane.

| Core | Lane 0 FPS at assumed 200 MHz | Generic LUT6 | Flip-flops | Logical memory bits |
| --- | ---: | ---: | ---: | ---: |
| AVC PCM encoder | 55.01 | 156 | 35 | 0 |
| AVC PCM decoder | 55.02 | 169 | 38 | 0 |
| AV1 spatial encoder with LAST reference | 105.18 | 5,412 | 929 | 556,416 |

AVC reproduced every visible sample and used about 756 Mb/s at 30 FPS.
The restricted AV1 lane 0 used about 1.17 Mb/s at 30 FPS and scored
28.36 dB pooled PSNR, 0.934 SSIM and 13.58 mean VMAF. This run quantifies how
much spatial detail the existing 32×32 block-mean profile loses on the fixture.
The report scores that profile at its generated bitrate. Hosted parallel
replays exercise independent RTL instances and do not model a shared memory bus.

```sh
python3 benchmarks/streaming/native_codec_controls.py --ffmpeg ffmpeg --yosys yosys \
  --output native-codec-controls.json
```

The [LCEVC report](lcevc-control.json) uses four AVC plus LCEVC segments from
the [public Shaka/V-Nova demo](https://raw.githubusercontent.com/shaka-project/shaka-player/main/demo/common/assets.js).
It pairs the first 24 timestamps at 428×480 base resolution and 856×480
enhanced resolution. It records output hashes and all three throughput trials
per stream count. The enhanced hashes vary across repetitions, and the clips
have no aligned original for a PSNR, SSIM or VMAF score. Use FFmpeg 8.0 built
with the [LCEVC decoder SDK 3.3.9](https://github.com/v-novaltd/LCEVCdec/releases/tag/3.3.9).

```sh
python3 benchmarks/streaming/lcevc_control.py --ffmpeg ffmpeg --sdk-version 3.3.9 \
  --output lcevc-control.json segment1.ts segment2.ts segment3.ts segment4.ts
```

## Streaming and device formats

The [transport benchmark](prototype-benchmarks.json) covers all 13 framer
profiles under independent-lane and stalled simulation. Its fixed-mode
resource counts cover the RTL boundary. The [shared egress report](shared-egress.json)
records exact bytes, contention, deadlines and generic area for packet-level
round-robin arbitration, including paced 1080p ST 2110-20 at 30 and 60 FPS.
The [endpoint replay](interop.json)
feeds real media through every framer mode and verifies the receivers or
media boundaries below. Network replay uses local sockets and software
control planes. Those runs verify reconstruction at the offered frame rate.
Network capacity and FPGA link timing remain separate measurements.

The shared byte-wide egress delivered these per-stream rates for paced
1080p ST 2110-20 at an assumed 200 MHz. Each lane delivered all four offered
frames with exact visible samples. Deadline misses count frames completed after
their next release time.

| Streams | Offered FPS each | Delivered FPS each | Deadline misses each |
| ---: | ---: | ---: | ---: |
| 1 | 30 | 30.00 | 0 / 4 |
| 1 | 60 | 34.85 | 4 / 4 |
| 2 | 30 and 60 | 17.44 | 4 / 4 |
| 4 | 30 and 60 | 8.72 | 4 / 4 |

The four-lane shared framer and arbiter mapped to 3,174 generic LUT6 and
901 flip-flops. Separate local RTP and SRT tests each decoded 24 exact
frames per stream across four concurrent connections. The SRT loss case
recovered after 32 dropped first transmissions and 45 delayed datagrams.

| Format | Endpoint replay | Open integration work |
| --- | --- | --- |
| RTP/UDP | One, two and four FFmpeg sessions decoded 24 exact H.264 frames per lane from a [portable FU-A packetizer](avc-rtp-rtl.json) | Receiver cadence, jitter, and loss under wider media loads |
| RTSP | FFmpeg decoded 24 exact frames via RTSP/TCP with SDP and interleaved RTP | UDP sessions, authentication and endurance |
| GigE Vision | GVSP data parser reassembled three exact 352×288 Mono8 images | Camera discovery, GVCP, leaders/trailers and resend |
| USB UVC | FID/EOF boundaries reassembled 24 exact JPEG pictures for FFmpeg decode | Descriptors, control exchange and real USB transfers |
| ST 2110-20 | FFmpeg received an exact 12-frame 10-bit 4:2:2 sequence over local UDP | PTP, traffic shaping and hardware transport |
| ST 2110-22 | RFC 9134 depacketization reconstructed six exact JPEG XS codestreams with picture boxes, then SVT decoded them | PTP, network pacing and a stock RTP endpoint |
| NDI | Stride removal preserved 3,686,400 visible UYVY bytes across two 720p images | NDI runtime, discovery and network sender/receiver |
| SRT | [One, two and four SRT streams](srt-resilience.json) recovered exact MPEG-TS bytes and decoded frames after local loss and reordering | Live-mode latency and WAN endurance |
| RTMP | Handshake and AMF publishing fixture delivered 24 exact frames in small one-chunk messages | Multi-chunk media, acknowledgments and reconnect |
| MPEG-TS | Independently demuxed and decoded 24 exact frames with the source mux supplying PSI/PES metadata | RTL mux, PCR scheduling and program continuity |
| WebRTC | Edge browser played 352×288 after MediaMTX converted the RTL RTP output to WHEP | Browser sample hashes, sustained playback, feedback and recovery |
| HLS | HTTP client decoded 24 exact frames across two TS segments | Multiple renditions, switching, and live playlist edges |
| MPEG-DASH | HTTP client decoded 24 exact frames per representation and verified four `mdat` boxes | Adaptive switching and live MPD updates |

Use FFmpeg with libx264 and libsrt, the SVT JPEG XS applications, and
Playwright with a Chromium browser and [MediaMTX v1.15.6](https://github.com/bluenviron/mediamtx/releases/tag/v1.15.6).
Use `--profile` to isolate one path. The browser case records playback and
drop counts independently from pixel hashes.

```sh
python3 streaming/interop.py --ffmpeg ffmpeg \
  --jpeg-xs-encoder SvtJpegxsEncApp --jpeg-xs-decoder SvtJpegxsDecApp \
  --mediamtx mediamtx --browser /path/to/chromium --output interop.json
```
