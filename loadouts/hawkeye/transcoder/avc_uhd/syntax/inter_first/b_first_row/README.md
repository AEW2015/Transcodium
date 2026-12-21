# Complete first row of original Sony B AU 1

The joined RTL replay reconstructed all 240 first-row macroblocks in order from a single 1,426-byte original CABAC window. Each stall schedule matched 92,160 prediction samples against instrumented FFmpeg and 92,160 reconstructed samples against unmodified FFmpeg. Each schedule checked 994,048 reference fetches. The last row macroblock’s terminate bin is zero at bit 11405, range 508, and offset 495. The original slice continues into the next row. [Replay receipt](sony-b-first-row.json)

MB167 uses the original B-skip syntax and inherits quarter-luma motion (+15, −25) and the retained L1 surface. It preserves QP 21. Its only probability update is skip context 25, followed by the terminate bin. The next macroblock uses skip context 24, proving that the skip state reached the following macroblock. MB200, MB232, and MB235 exercise chroma-only coded block pattern 16. The replay includes the original [zero-residual and L1 8×8 cases](../b_grid/README.md).

## Reproduce

Generate the source inventory and the sealed rectangular and grid work directories as shown in the [grid replay procedure](../b_grid/README.md). The first-row replay checks the source hashes and the 167-block CABAC prefix. It then compiles and runs the skip continuation with one Verilator worker.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_first_row/test_sony_b_first_row.py \
  "$FIRST_ROW_WORK" "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$ROW_ORACLE" \
  "$SPLIT_WORK" "$RECT_WORK" "$GRID_WORK" --blocks 240 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
