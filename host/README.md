# QPR8 host packet validation

`validate.py` accepts one 524,288-byte mixed QPR8 result envelope from the Z-S5 all-intra design. It validates the trailer, frame identifier, profile, clock, quantizers, per-lane tags, lengths and zero padding. It reconstructs native AV1 sequence and frame headers around each entropy tile, then invokes FFmpeg to decode one picture per lane. It explicitly crops the decoder output to the visible lane dimensions and checks the resulting 8-bit I420 byte count. It prints SHA-256 digests for the native stream and decoded picture. A successful decode checks interoperability. Quantitative quality and pixel accuracy require a separate reference comparison.

Requires Python 3.10 or later and an FFmpeg executable with an AV1 decoder and the `obu` demuxer. No Python packages or board connection are required.

```sh
python3 host/validate.py build/sim/result.envelopes --frame-id 0x34567890ffff0000
```

If FFmpeg is not on `PATH`, pass `--ffmpeg /path/to/ffmpeg`. To retain the four reconstructed native streams, pass `--write-dir build/av1`. The input must contain exactly one mixed envelope. Split-mode upper-only returns and separate pilot records are not accepted. The ID must be provided explicitly and match the footer.

The four output dimensions are 1920×1080, 1920×1080, 1280×720 and 960×540. The coded superblock raster is padded before decoding. The frame-header templates and QPR8 parser derive from the Transcodium CertusPro all-intra packet assembly. The validator accepts the Z-S5 dynamic Q choices and checks structural integrity. It does not validate progressive transport, board timing, repeatability, bitrate caps over a sequence, or visual quality.

For Python callers, `parse(data, expected_id)` returns `(frame_id, ticks, sizes, quantizers, streams)`. Streams are native AV1 byte strings in 8, 6, 4, 2 Mb/s cap order. `packet(tile, width, height, q)` builds a stream for one supported geometry and quantizer.
