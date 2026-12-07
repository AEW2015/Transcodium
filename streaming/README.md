# Portable FPGA streaming prototypes

The [qualification roadmap](../docs/streaming-roadmap.md) covers all candidate
codecs and transports and records the seven-branch review. This directory
contains board-independent SystemVerilog, Verilator test drivers, and an FFmpeg
oracle for QOI. All interfaces use synchronous ready/valid handshakes.

## Running

Use Python 3, Verilator 5, a C++17 compiler and FFmpeg with the QOI decoder.

```sh
python3 streaming/test.py --report transport.csv --qoi-report qoi.csv --cadence-report cadence.csv --quality-report quality.json
```

On Windows, use the MSYS2 UCRT64 Verilator and C++ toolchain and pass
`--bash C:/msys64/usr/bin/bash.exe` from a shell with the UCRT64 and MSYS2
tool directories on PATH. The runner builds models in a temporary directory.

## Prototype coverage

| Method | Simulated RTL boundary | Integration work for a complete endpoint |
| --- | --- | --- |
| RTP/UDP | Fixed RTP v2 header and caller-supplied media payload | UDP/IP/Ethernet, media fragmentation, RTCP |
| RTSP | RTP framed on an RTSP TCP interleaved channel | RTSP session control, SDP, TCP |
| GigE Vision | Legacy GVSP image data header and payload | GVCP, stream discovery, leader/trailer, resend |
| USB UVC | Two-byte UVC payload header with FID and EOF | Descriptors, requests, endpoint scheduling, USB controller |
| ST 2110-20 | One progressive 10-bit 4:2:2 RFC 4175 line segment per RTP packet | Pixel-group packing, SDP, PTP and traffic shaping |
| ST 2110-22 | RTP header and four caller-supplied RFC 9134 JPEG XS payload-header bytes | JPEG XS encoding, picture-segment construction, fragmentation, SDP, PTP and shaping |
| NDI | Removes row padding from a packed UYVY frame at the SDK boundary | SDK sender/receiver, discovery and network interoperability |
| SRT | MPEG-TS packet generation for an SRT sender | SRT handshake, retransmission, timing and encryption |
| RTMP | Format-0 video message chunk up to 128 bytes | Handshake, control messages, AMF and multi-chunk messages |
| MPEG-TS | 188-byte packet from a bounded payload, including adaptation stuffing | PES and PSI generation, PCR and mux scheduling |
| WebRTC | Clear RTP media framing at the SRTP boundary | Signaling, ICE, DTLS-SRTP, feedback and browser interoperability |
| HLS | MPEG-TS packets for a segment writer | Segment/GOP selection, playlists and HTTP serving |
| MPEG-DASH | 32-bit-size ISO BMFF `mdat` box and sample bytes | Initialization and `moof` boxes, MPD, HTTP and representation switching |

Protocol field layouts are based on [RTP](https://www.rfc-editor.org/rfc/rfc3550.html),
[RTSP interleaving](https://www.rfc-editor.org/rfc/rfc7826.html#section-14),
[RFC 4175 raw video](https://www.rfc-editor.org/rfc/rfc4175.html),
and [RFC 9134 JPEG XS](https://www.rfc-editor.org/rfc/rfc9134.html).

`stream_framer.sv` accepts one descriptor when `request_ready` is high. A
descriptor supplies the format, payload length and protocol metadata. The caller
then supplies exactly the declared bytes. For NDI, length denotes row count,
`row` denotes visible bytes per row and `offset` denotes byte stride. Supply
complete rows including padding. The last marked output byte can precede the
last padding byte consumed. Hold data and valid stable until ready. Reset
discards an in-flight packet. A rejected descriptor pulses `rejected` and
consumes zero payload bytes.

- **Mode order.** RTP 0, RTSP 1, GVSP 2, UVC 3, ST 2110-20 4, ST 2110-22 5,
  NDI 6, SRT 7, RTMP 8, MPEG-TS 9, WebRTC 10, HLS 11, DASH 12.
- **RTP and derivatives.** The caller supplies sequence, 90 kHz timestamp,
  SSRC, payload type and marker. For RTSP, the low byte of `extra` selects
  the interleaved channel. ST 2110-20 takes the high sequence bits in the low
  half of `extra`, plus line number and even pixel offset. Its payload length
  must be a multiple of the five-byte pixel group. ST 2110-22 prepends all four
  bytes of `extra` in network byte order.
- **GVSP, UVC and RTMP.** GVSP uses sequence for the block ID and the low 24
  bits of `extra` for the packet ID. UVC maps marker to EOF and `frame_id`
  to FID. RTMP uses the stream ID and millisecond timestamp.
- **TS profiles.** The low 13 stream-ID bits select PID. The low four sequence
  bits select the continuity counter. Marker represents payload-unit start.
  Accepts 1–184 payload bytes and emits one packet.

`qoi_encoder.sv` implements RGB and RGBA QOI encoding with all six opcodes
and a fixed sRGB colorspace indicator. The source supplies one RGBA pixel per
accepted beat in R, G, B, A byte order and exactly width × height pixels per
frame. RGB mode supplies opaque alpha internally. The Verilator driver
generates directed RGB/RGBA fixtures that FFmpeg decodes and compares
byte-for-byte against the source. The remaining codec targets are listed in
the roadmap for future RTL work.

## Measurement boundary

The transport driver checks bytes, frame markers, invalid descriptors and reset.
It records total cycles and bytes, per-lane final delivery cycles, and worst
descriptor-to-last-byte cycles for 1, 2 and 4 independent lanes. It runs both
without stalls and with deterministic source and sink stalls, and includes a
mixed-format replay. Each lane has its own datapath and sink in this model.
The QOI report gives frame size, encoded bytes and simulated cycles per image.

The cadence driver separately sends 16 synthetic 32×12 progressive
10-bit 4:2:2 frames per lane through the ST 2110-20 path. It reassembles
every row and compares all component samples. It offers 30, 60 and
120 FPS at an assumed 180 kHz simulation clock. It compares private sinks
with a shared single-byte-per-cycle sink using fixed round-robin slots.
Both models lose one sink cycle in thirteen. Each frame has a deadline one
offered period after release. Late frames drain and are counted separately
from sample errors. The CSV records modeled delivered FPS, deadline misses
and worst release-to-completion latency for each lane.

Verilator 5.024 passed all 84 transport sweeps and the paced frame checks.
FFmpeg 7.1 independently decoded all four QOI outputs to the exact source
pixels. The 64×19 RGBA fixture produced 5,418 bytes in 6,637 unstalled cycles
and 8,425 stalled cycles. All four-lane raw-video scenarios also had zero
sample mismatches.

| Four-lane raw replay | Private sinks, FPS per stream | Shared sink, FPS per stream | Shared sink misses per stream |
| --- | ---: | ---: | ---: |
| 30 FPS offered | 30.0 | 30.0 | 0 / 16 |
| 60 FPS offered | 60.0 | 34.6 | 16 / 16 |
| 120 FPS offered | 120.0 | 34.6 | 16 / 16 |

Use the reported cycle counts and an independently achieved hardware clock
to budget the real interface. The roadmap defines CPU, hardware power,
source-relative codec quality and endpoint endurance measurements.

## Full-raster benchmark and generic synthesis

Run the benchmark with Verilator, FFmpeg and Yosys. The FFmpeg build must
include a QOI decoder.

```sh
python3 streaming/benchmark.py --output prototype-benchmarks.json
```

`--yosys` also accepts YoWASP Yosys. On Windows, pass the MSYS2 Bash path
as in the regression command. For YoWASP in a restricted Windows workspace,
`YOWASP_MOUNT=/=.` allows the synthesizer to use the temporary working
directory. `--clock-mhz` sets the clock assumptions for FPS projections.

The [benchmark report](../benchmarks/streaming/prototype-benchmarks.json)
records the tool versions and source hashes. The synthesis section maps
the runtime-selectable framer, each of its 13 fixed-mode configurations,
and two QOI variants to generic LUT4 and LUT6 networks. It reports LUTs,
flip-flop bits, logical memory before mapping, and the longest
combinational LUT path in levels. These are generic synthesis counts.
Physical utilization, memory and DSP packing, and achievable clock rate
depend on the target and its implementation flow.

| Generic build | LUT4 | LUT6 | Flip-flop bits | Longest LUT6 path |
| --- | ---: | ---: | ---: | ---: |
| Runtime-selectable framer | 996 | 793 | 224 | 28 levels |
| Fixed ST 2110-20 framer | 289 | 227 | 179 | 8 levels |
| QOI baseline | 3,438 | 2,935 | 2,223 | 14 levels |
| QOI with overlapping drain | 3,414 | 3,074 | 2,223 | 14 levels |

The simulation section includes 84 packet-level cases and two 1920×1080
frames per lane through ST 2110-20. The raw raster run sends up to 464
pixels per RTP packet, with 10-bit 4:2:2 samples. It includes dedicated
and fixed-slot shared sinks, each with one unavailable sink cycle in
thirteen. RTP byte counts include RTP and RFC 4175 headers. The QOI
runner encodes synthetic flat, gradient, and noise images and compares
FFmpeg-decoded pixels against the source. The opt-in `OVERLAP_DRAIN`
variant can accept the next pixel on the cycle the last byte of the
previous opcode leaves. The benchmark requires identical encoded bytes
between the two QOI variants. FPS at 100 and 200 MHz is
projected from simulated cycles. The report also gives the clock
required by the slowest observed frame at 30, 60 and 120 FPS.

| 1080p ST 2110-20 sink configuration | Worst observed frame, cycles | FPS per stream at assumed 200 MHz | Clock required for 60 FPS per stream |
| --- | ---: | ---: | ---: |
| One, two or four private byte-wide sinks | 5,738,349 | 34.85 | 344.30 MHz |
| Four lanes sharing one byte-wide sink | 22,932,000 | 8.72 | 1,375.92 MHz |

The full-raster runs compared every reconstructed sample over 22
frames across the lane configurations. The required clock is based on
these observed frames and the declared backpressure model.

| 1080p QOI input | Baseline FPS at assumed 200 MHz | Overlapping-drain FPS at assumed 200 MHz |
| --- | ---: | ---: |
| Flat RGB | 94.92 | 96.45 |
| Gradient RGB | 48.19 | 96.30 |
| RGBA noise | 16.09 | 19.31 |
| RGBA noise with seeded stalls | 12.59 | 14.48 |

Both QOI variants produced identical bitstreams for every fixture.
FFmpeg reconstructed all eight images exactly. The noise cases show
how output bytes per pixel and backpressure affect frame rate.

### One shared packet output

`shared_stream_bank` connects independent framers to a packet-level
round-robin arbiter. A grant lasts through the packet's last byte and holds
the first byte and lane identity stable under backpressure. The arbiter
allows gaps from the selected producer, so a producer that stalls mid-packet
can delay other streams until the packet finishes.

The [shared egress benchmark](../benchmarks/streaming/shared-egress.json)
checked 1,456 exact packets spanning all 13 formats across 1, 2 and 4 active
lanes. Each lane used distinct headers and payloads. The four-lane unpaced
case delivered 0.987 bytes/cycle without injected stalls and 0.708
bytes/cycle with seeded source and sink stalls. At an assumed 200 MHz those
rates project to 1,579 and 1,133 Mb/s of framed bytes. With the same stalls,
four lanes missed 201 of 208 packet deadlines at a 320-cycle release period
per lane. At a 900-cycle period, all 208 met the deadline. The benchmark
records per-lane grant and delivery latency percentiles as well as cycle counts.

Generic synthesis estimates 32 LUT6 and 5 flip-flops for the four-lane
arbiter alone. With all four runtime-selectable framers the estimate is
3,174 LUT6 and 901 flip-flops. The same report includes full-raster
ST 2110-20 using round-robin arbitration and one unavailable cycle in
thirteen. It checked 56 complete 1080p pictures and 232,243,200 visible
component samples through the shared output.

| Streams | Delivered FPS per stream when offered 30 | Misses per stream out of four | Delivered FPS per stream when offered 60 | Misses per stream out of four |
| --- | ---: | ---: | ---: | ---: |
| 1 | 30.00 | 0 | 34.85 | 4 |
| 2 | 17.44 | 4 | 17.44 | 4 |
| 4 | 8.72 | 4 | 8.72 | 4 |

The rate uses the 200 MHz scenario and frame completion intervals. The
raster tests above use a fixed-slot scheduler for comparison.

```sh
python3 streaming/shared_benchmark.py --raw-full-hd --yosys yosys --output shared-egress.json
```

### AVC RTP fragmentation and SRT recovery

`avc_rtp_packetizer` accepts a length-delimited H.264 NAL and emits
single-NAL or FU-A RTP packets with sequence rollover and the access-unit
marker on the last packet. With a 1,100-byte cap, the [RTP benchmark](../benchmarks/streaming/avc-rtp-rtl.json)
matched all 310 media packets from the first source. FFmpeg decoded 24
exact frames per lane in one, two and four concurrent UDP sessions. The
256-byte cap produced 1,027 exact media packets. Generic mapping
for the 1,100-byte cap used 460 LUT6 and 256 flip-flops. The packetizer emits
RTP bytes. The host still supplies UDP/IP, NAL boundaries and timestamps.
See [RFC 6184](https://www.rfc-editor.org/rfc/rfc6184).

The [SRT recovery benchmark](../benchmarks/streaming/srt-resilience.json)
uses the RTL MPEG-TS output with an SRT file sender and an FFmpeg receiver
on loopback. The four-stream impairment run dropped 32 first transmissions
and delayed 45 datagrams by 24 ms. It recovered all 467,744 bytes and 96
decoded frames exactly. The report includes the one- and two-stream cases,
unimpaired controls and datagram counts for each connection.

```sh
python3 streaming/avc_rtp_benchmark.py --ffmpeg ffmpeg --yosys yosys --output avc-rtp-rtl.json
python3 streaming/srt_resilience.py --ffmpeg ffmpeg --srt-send srt-file-transmit --output srt-resilience.json
```

## Quality reporting

The [baseline JSON](../benchmarks/streaming/quality.json) records the tool
versions and per-channel or per-plane sample counts, mismatches, maximum
absolute error, MSE, and PSNR. `"+inf"` denotes zero MSE. QOI rows include
source and independently decoded RGBA hashes, the encoded hash and size, and
encoding cycles. RGB fixtures compare against an RGBA reference with opaque
alpha. The raw-video rows identify each lane, offered and delivered FPS,
frame count, and deadline misses so exact reconstruction can be evaluated
alongside timely delivery.

| Simulated path | Compared data | Mismatches | PSNR |
| --- | --- | ---: | --- |
| QOI RGB/RGBA | 4 FFmpeg-decoded images, 2,994 pixels | 0 | +∞ across R, G, B and A |
| ST 2110-20 raw 10-bit 4:2:2 | 672 frames across 42 lane/configuration results, 516,096 component samples | 0 | +∞ across Y, Cb and Cr |

The other transport modes report byte-for-byte framing and payload
preservation. The archived Agilex 5 HEVC-to-AV1 capture provides a separate
worked example of [lossy quality scoring](../benchmarks/agilex5/README.md).
For a lossy codec, report source-relative PSNR and SSIM by
plane, and VMAF when the viewing conditions suit the chosen model. Match
bitrate, frame alignment, geometry, range, and color metadata across
comparisons. Include per-scene scores and lower-tail results, plus encoded
bitrate, delivered FPS, and deadline misses per stream.
