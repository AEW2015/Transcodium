# Sony continuous first I slice

This replay traces and reconstructs the complete first slice of Sony access unit 0, at native PTS 2002. The RTL initializes CABAC once from the original RBSP. It retains prior QP, CABAC contexts, and accepted top and left pixels across all 16 macroblock rows. The independent FFmpeg trace checks the original modes, signed coefficient levels, and terminate bins. The separate arithmetic replay checks bit position, range, and offset against the RTL at every macroblock. [Two-row baseline](../native_row2/sony-native-two-rows.json)

The first slice contains 3,508 Intra16 and 332 Intra8 macroblocks. It reaches its original asserted terminate bin at MB 3839 after 2,114,005 CABAC source bits. Both stall tests match 1,474,560 I420 samples against the pinned stock frame and check the diagnostic bit counter through 32 wraps. [First-slice verification receipt](sony-native-first-slice.json)

## Reproduce

Run the original native first-row comparison to obtain its pinned private source AU and stock I420 picture. Use the verified original Annex B fixture, header trace, and syntax checkpoints with the pinned FFmpeg 8.0 source archive.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_first_slice/test_sony_native_first_slice.py \
  "$PRIVATE_FIRST_SLICE" "$PRIVATE_ROW" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" \
  "$QP_SEAMS" "$I_SYNTAX_VECTORS" "$FFMPEG_8_SOURCE_ARCHIVE" --verilator "$VERILATOR"
```

The result covers the first of eight actual I slices. The next gate joins all eight source slices into the verified full UHD I420 surface. [Complete-picture software reference](../../reference/sony-first-i-picture.json)
