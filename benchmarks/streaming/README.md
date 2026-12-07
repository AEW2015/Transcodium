# Codec and streaming format evidence

This index covers the candidate list in the [qualification roadmap](../../docs/streaming-roadmap.md).
The table distinguishes a software codec control, a portable RTL codec or
framer, and a previously measured board route. Those results answer different
questions about syntax, decoded quality, and deployable throughput.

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
two-decoder reconstruction verification on a real board output.

| Target | Software control covered | Portable RTL or board evidence |
| --- | --- | --- |
| JPEG | Baseline lossy 4:2:0 stills | [Baseline grayscale encoder](../../codecs/jpeg/README.md), independent decode and resource measurements |
| MJPEG | AVI with baseline 4:2:0 JPEG pictures | [Grayscale concatenated JPEG images](../../codecs/jpeg/README.md), independent decode and resource measurements |
| JPEG-LS | Exact RGB over a still sequence | Regular/run-mode predictor and entropy are the next portable codec target |
| JPEG 2000 | Reversible RGB stills with OpenJPEG | Transform and code-block RTL open |
| Motion JPEG 2000 | JPEG 2000 video track with an `mjp2` brand and sample entry | Transform and code-block RTL open |
| JPEG XS | SVT reference encode and decode using 8-bit 4:2:2 at 4 bpp | ST 2110-22 framer has a JPEG XS payload boundary |
| JPEG XL | Exact RGB and a lossy RGB control | Portable codec RTL open |
| PNG | Exact 8-bit RGB | Predictors and DEFLATE are separate implementation work |
| WebP | Lossy 4:2:0 and exact RGBA controls | Portable codec RTL open |
| QOI | Exact RGB | Portable RGB/RGBA encoder, 1080p benchmarks, independent decoded hashes |
| ProRes | ProRes 422 Standard | SCU200, Agilex 5, HawkEye and Avant-E route evidence |
| DNxHD | 1080p DNxHD 145, 8-bit 4:2:2 | Portable codec RTL open |
| DNxHR | DNxHR HQ, 8-bit 4:2:2 | Portable codec RTL open |
| CineForm | 10-bit 4:2:2 | Portable wavelet codec RTL open |
| FFV1 | Exact, version 3 with slice CRC | Portable codec RTL open |
| HuffYUV | Exact 4:2:2 | Portable codec RTL open |
| UT Video | Exact 4:2:2 | Portable codec RTL open |
| VC-2 | Lossy 10-bit 4:2:2 profile | Portable wavelet codec RTL open |
| MPEG-1 | MPEG-1 Video elementary stream | Portable codec RTL open |
| MPEG-2 | MPEG-2 Video elementary stream | Portable codec RTL open |
| MPEG-4 Part 2 | FFmpeg MPEG-4 encode and decode | Portable codec RTL open |
| H.263 | CIF H.263 elementary stream | Portable codec RTL open |
| H.264 / AVC | libx264 control | Restricted AVC diagnostic and PCM evidence on SCU200, HawkEye and Avant-E |
| H.265 / HEVC | libx265 control | Restricted Main-profile routes and reusable reference access in the repository |
| H.266 / VVC | VVenC Main 10 elementary stream decoded by FFmpeg | Portable codec RTL open |
| VP8 | libvpx realtime control | Portable codec RTL open |
| VP9 | libvpx-vp9 realtime control | Portable codec RTL open |
| AV1 | libaom control | Restricted board encoders and independently decoded captures |
| VC-1 | Decode-only Advanced Profile FATE vectors under 1, 2 and 4 lanes | Portable codec RTL open |
| LCEVC | Enhancement-aware decode requires the base/enhancement fixture and decoder | Separate enhancement-layer RTL and matched-rate quality gate open |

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

## Streaming and device formats

The [transport benchmark](prototype-benchmarks.json) covers all 13 framer
profiles under independent-lane and stalled simulation. Its fixed-mode
resource counts cover the listed RTL boundary. The portable endpoints
still need the following integration checks.

| Format | Verified RTL surface | Endpoint evidence still needed |
| --- | --- | --- |
| RTP/UDP | RTP header and payload under stalls and concurrency | UDP/IP loopback, fragmentation/MTU and receiver jitter |
| RTSP | RTP over RTSP TCP interleaving | SETUP/PLAY/TEARDOWN, SDP and TCP server |
| GigE Vision | Legacy GVSP data fragment header | Camera discovery, GVCP, leaders/trailers and packet resend |
| USB UVC | UVC two-byte payload, FID and EOF | Descriptors, control exchange and real USB transfers |
| ST 2110-20 | RFC 4175 scan-line payload and exact 1080p samples | Network interoperability, PTP and traffic shaping |
| ST 2110-22 | RFC 9134 JPEG XS framing boundary | Picture header and fragment integration, PTP and network pacing |
| NDI | Packed UYVY stride/padding removal | NDI runtime, discovery and physical sender/receiver |
| SRT | MPEG-TS payload framing for a sender | SRT handshake, network loss/retransmit and recovery |
| RTMP | Single type-0 video message chunk | Handshake, AMF and multi-chunk transport |
| MPEG-TS | 188-byte packet and adaptation stuffing | PSI/PES/PCR timeline and independent demux of a multiplex |
| WebRTC | Clear RTP media boundary | ICE, DTLS-SRTP, browser decode and feedback |
| HLS | TS packet framing for segment data | Playlists, duration, boundaries and HTTP client playback |
| MPEG-DASH | `mdat` box and sample data | Media fragments, initialization and MPD with representation switching |
