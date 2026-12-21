# Sony continuous first-slice top row

The replay starts once from the original CABAC bytes of Sony access unit 0 at native PTS 2002. It uses the verified native I-slice entropy and pixel stages to walk the first 240 macroblocks while retaining CABAC contexts, previous QP, and accepted right-edge pixels. The harness preserves the sealed pair source and selects a 240-macroblock limit in its private copy of the test connection. [Native pair pixel receipt](../native_pair/pixels/sony-native-pair-pixels.json)

The pinned stock FFmpeg decode produces the complete UHD I420 surface used for the row comparison. A separate pinned FFmpeg decoder records the first row's headers, unscaled signed levels, and actual terminate bins. A standalone arithmetic model checks those fields and supplies the exact bit count, range, and offset expected after every RTL macroblock. The row ends at MB 239 with a live zero terminate bin. The first slice itself ends at MB 3839, where the software reference observes the asserted source bin. [Whole-row receipt](sony-native-first-row.json) · [First I-picture reference](../../reference/sony-first-i-picture.json)

## Reproduce

Use the original Sony MP4, the verified private native Annex B fixture, the original header trace, both private syntax outputs, the pinned FFmpeg 8.0 archive, and the same stock FFmpeg executable used for the first-picture reference. The compressed bytes, decoded frame, coefficient trace, and replay vectors stay in private scratch.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_row/test_sony_native_row.py \
  "$PRIVATE_ROW" "$CLIP" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" "$QP_SEAMS" "$I_SYNTAX_VECTORS" \
  "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

The next integration needs previous-row entropy metadata and Y, Cb, and Cr samples, including luma top-right availability and top-left corners. That allows continuous traversal across rows and exact comparison of the complete first I-picture surface. [Slice traversal](../slice/README.md)
