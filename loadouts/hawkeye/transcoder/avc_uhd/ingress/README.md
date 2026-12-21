# Native Sony AVC ingress

The ingress accepts the Annex B access units prepared from the original Sony A7C MP4. The input keeps the original coded 3840×2160 High Profile level 5.1 NALs and their decode order. The preparation step changes the container framing and copies its SPS and both PPS NALs before each IDR. [Fixture preparation](../../../tests/p5-avc-ingress/README.md)

`avc_annexb_rbsp.sv` accepts one byte per ready/valid transfer and uses `byte_last` to end each access unit. It accepts three- and four-byte start codes and removes emulation-prevention bytes. `nal_start` carries the original one-byte header. Each payload token carries zero to three RBSP bytes with the oldest byte in bits 7:0. `nal_end` accompanies the last token and may occur with an empty payload. `au_end` identifies the access-unit boundary. The token and qualifiers remain stable during backpressure.

`avc_header_prefix.sv` parses SPS geometry and POC widths, PPS IDs and coding flags, and each CABAC slice header. A successful slice event includes the slice type, first macroblock, frame number, POC LSB, reference counts, marking flags, QP, `cabac_init_idc` and deblocking fields. The supported path uses progressive, uncropped 8-bit 4:2:0 with POC type 0, one slice group, default reference-list ordering and sliding-window reference marking. The parser checks CABAC byte-alignment ones. PPS scaling-matrix presence is reported for the future inverse quantizer.

On a successful slice event, the low `8 * event_prefix_bytes` bits of `event_prefix` hold the captured RBSP prefix with the oldest byte at the most significant occupied end. Start the CABAC client at `event_cabac_start_byte`, counted from the first RBSP byte after the NAL header. That byte begins the nine initial CABAC offset bits. Continue through the rest of the prefix and then the `slice_data` ready/valid stream. The continuation is packed oldest byte first in bits 7:0, and `slice_data_last` may occur on an empty token. `event_prefix_last` means the whole NAL fits in the prefix. A framing fault in the continuation is visible through `slice_data_error` and a failed header event. After reset, deliver each referenced PPS and SPS before the first dependent slice.

The prefix stage covers the Sony bitstream syntax through the CABAC handoff. Full PPS scaling-list parsing, reconstructed reference management, macroblock entropy syntax, inverse reconstruction and physical integration are separate milestones.

## Reproduce the ingress replay

Run from the repo root with `SONY` set to the original local MP4. Use a private scratch directory for the compressed bytes and trace. The verifier requires Verilator, a C++ compiler, zlib development headers and FFmpeg with `trace_headers`.

```sh
SCRATCH=$(mktemp -d)

python3 loadouts/hawkeye/tests/p5-avc-ingress/prepare_native_avc.py \
  "$SONY" "$SCRATCH/sony" --ffmpeg "$FFMPEG"

python3 loadouts/hawkeye/transcoder/avc_uhd/ingress/verify_ingress.py \
  "$SCRATCH/sony" "$SCRATCH/replay" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

The test compares every NAL boundary, size and RBSP CRC32, every reported syntax field against FFmpeg, and each CABAC payload and its first nine bits against the unescaped input at the FFmpeg-reported offset. It introduces stalls at the input, header event output and CABAC payload output. Directed cases cover mixed start-code widths, trailing zeros, a forbidden NAL header bit, a truncated SPS, a missing PPS, an invalid emulation-prevention sequence, a zero where CABAC alignment requires a one, and a CABAC payload wholly contained in the prefix. [Replay result](result.json)
