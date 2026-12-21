# Sony native decoding through the first second-row Intra8 macroblock

This staged replay extends the verified first-row-boundary connection through original macroblock 253, the first Intra8 macroblock in the second source row. One native CABAC initialization drives all 254 macroblocks. The row store receives accepted reconstructed top samples and entropy metadata. At MB 253, the Intra8 engine takes its left samples from accepted live pixels and its top, upper-right, and corner samples from the row store. Internal I8 reference samples come from previously accepted blocks in the same macroblock. [Verified row crossing](../native_row_cross/sony-native-row-cross.json) · [Intra8 edge selector](../intra8_two_edges/README.md)

The preceding thirteen macroblocks of the second row also exercise both-edge Intra16 and chroma prediction. The staging uses the existing plane, DC, horizontal and vertical prediction engines and collects their rows for the existing 4×4 inverse residual stages. An independent arithmetic replay compares modes, QP, and signed levels against the pinned FFmpeg source trace. The RTL checks every actual terminate bin and its range, offset, and bit position. Both stall schedules compare all 97,536 accepted I420 samples to stock FFmpeg. [Live Intra8 verification receipt](sony-native-live-i8.json)

## Reproduce

Run the native first-row and isolated two-edge Intra8 comparisons first. Their private outputs supply the pinned stock frame and independent normalized coefficient trace. The verified original Annex B fixture and header trace supply the unchanged source and PPS metadata.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/native_row_i8/test_sony_native_live_i8.py \
  "$PRIVATE_LIVE_I8" "$PRIVATE_ROW" "$PRIVATE_I8" "$SONY_ANNEXB" "$FFMPEG_HEADER_TRACE" \
  "$QP_SEAMS" "$I_SYNTAX_VECTORS" --verilator "$VERILATOR"
```

The last checked macroblock is 253. Whole-picture acceptance still requires all later rows, continuous slice traversal through the actual asserted terminate bins, and the exact UHD I420 surface comparison. [Complete first-picture software reference](../../reference/sony-first-i-picture.json)
