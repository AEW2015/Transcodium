# Native Sony B zero residual and L1 8×8 through MB166

The joined RTL replay reconstructs macroblocks 0–166 of the original Sony B AU 1 from a single 1,054-byte CABAC window. Each of the two stall schedules checked 64,128 prediction samples, 64,128 reconstructed samples, and 643,456 reference fetches. Reconstruction matched unmodified FFmpeg. The last verified terminate bin is at bit 8425 with arithmetic range 480 and offset 479. [Replay receipt](sony-b-grid.json)

MB30 has coded block pattern zero. It preserves the prior QP, issues zero residual coefficients, and produces reconstruction equal to its motion prediction. MB32 reads four L1 8×8 subtypes from the original CABAC stream. The four quarter-luma vectors in raster order are (+6, −32), (+48, −36), (+10, −37), and (+12, −38). The next macroblock uses the two right-edge vectors in its independently verified motion prediction. The replay ends immediately before the first B-skip at MB167. [Source inventory](../b_row/sony-b-first-row-inventory.json)

## Reproduce

Use the source files and work directories from the [rectangular replay](../b_rect/README.md). The grid replay checks the rectangular source hashes and its original CABAC prefix. It compiles the four-partition motion controller together with the shared grid predictor using one worker.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_grid/test_sony_b_grid.py \
  "$GRID_WORK" "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$ROW_ORACLE" "$SPLIT_WORK" "$RECT_WORK" \
  --blocks 167 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
