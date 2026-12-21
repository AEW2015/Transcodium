# Sony native first two I-slice rows

The staged RTL starts CABAC once from the unchanged first Sony I slice and reconstructs both complete macroblock rows through MB 479. It keeps the previous QP and CABAC contexts live across the row change. The banked row store supplies accepted top samples and coded flags, and the current row supplies accepted left pixels. The second row contains 224 Intra16 and 16 Intra8 macroblocks. [Live MB 253 baseline](../native_row_i8/sony-native-live-i8.json)

Both stall schedules match 480 macroblocks and all 184,320 accepted I420 samples against the pinned stock FFmpeg frame. The standalone source model checks modes and signed levels against the independent FFmpeg coefficient trace. The RTL checks the original bit position, range, and offset at each actual zero terminate bin. The diagnostic bit counter wraps twice during this source window, and the testbench verifies the cumulative position through bit 151,820. [Two-row verification receipt](sony-native-two-rows.json)

The last macroblock is original MB 479 at the far-right edge. It uses Intra16 luma plane prediction and chroma plane prediction at QP 4. The replay asserts that the row buffer supplies its top and upper-left neighbors and marks upper-right unavailable with a zero payload. MB 479's real terminate bin is zero. The first slice's actual asserted terminate bin remains at MB 3839, as observed in the independent source reference. [Original first-picture reference](../../reference/sony-first-i-picture.json)

## Reproduce

Run the original first-row and isolated two-edge Intra8 replays to generate the pinned private stock I420 picture and normalized FFmpeg coefficient trace. Use the same native Annex B fixture, original PPS header trace, and prior syntax vectors.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_row2/test_sony_native_two_rows.py \
  "$PRIVATE_TWO_ROWS" "$PRIVATE_ROW" "$PRIVATE_I8" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" \
  "$QP_SEAMS" "$I_SYNTAX_VECTORS" --verilator "$VERILATOR"
```

The RTL comparison covers two complete rows within the first slice. Full-picture verification still requires the remaining native rows, every asserted slice boundary, and the complete UHD I420 comparison.
