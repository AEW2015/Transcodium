# Sony native CABAC across the first row boundary

The staged 241-macroblock integration starts CABAC once from the original Sony first I slice. Each accepted header and residual block contributes bottom-edge metadata. Accepted Y, Cb, and Cr pixel blocks contribute the bottom samples. Retirement writes both to the banked row store. The next macroblock starts type decoding when the row-store response is available. The previous QP and QP delta remain live when the column returns to zero and the left neighbors become unavailable. [Original top-row receipt](../native_row/sony-native-first-row.json) · [Previous-row store](../row_neighbors/README.md)

The first macroblock on row two is MB 240, Intra16 with luma DC prediction and vertical chroma prediction. Its QP is eight, inherited from MB 239. The QP delta is zero on both macroblocks. Its top Y, Cb, and Cr pixels in the RTL come from the first row's accepted reconstruction. Both stall tests match 241 complete macroblocks and 92,544 Y, Cb, and Cr samples against the pinned FFmpeg frame. The final actual zero terminate bin completes at source CABAC bit 55,334, range 408 and offset 284. The first slice ends later at MB 3839, as independently observed in FFmpeg. [Cross-row receipt](sony-native-row-cross.json)

## Reproduce

Run the native first-row gate first. The cross-row runner uses its pinned stock I420 image, the original native Annex B fixture and syntax trace, and the pinned FFmpeg source archive. It stages the bounded cross-row entropy and reconstruction changes in private scratch from the exact sealed source.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_row_cross/test_sony_native_row_cross.py \
  "$PRIVATE_CROSS_ROW" "$PRIVATE_ROW" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" \
  "$QP_SEAMS" "$I_SYNTAX_VECTORS" "$FFMPEG_8_SOURCE_ARCHIVE" --verilator "$VERILATOR"
```

The bounded test ends after the first macroblock of row two. Extending it across the row requires combining left and top predictions and routing the upper-right and corner samples for Intra8. Picture completion also needs the remaining source rows and all asserted slice boundaries. [Complete first-picture software reference](../../reference/sony-first-i-picture.json)
