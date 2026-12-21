# Sony second-row Intra8 prediction

`avc_uhd_intra8_block_edges.sv` selects H.264 prediction samples in TL, TR, BL, BR block order. TL takes the external upper-left corner. TR takes its corner from the previous row and the upper-right continuation from the next top macroblock. BL takes its corner from the left macroblock and its top samples from the two reconstructed upper blocks. BR takes its corner from reconstructed TL and marks upper-right unavailable, so the existing predictor repeats the last available top sample. External availability flags come from the slice traversal and previous-row buffer. [Previous-row interface](../row_neighbors/README.md)

The replay covers all 16 actual Intra8 macroblocks on the second row of the original Sony first I slice. The pinned FFmpeg source trace supplies the prediction modes, QP, and 1,026 nonzero signed levels. Stock decoded samples supply the external boundaries and expected outputs. The RTL uses its own accepted earlier blocks for the internal boundaries. Both stall schedules match all 64 blocks and 4,096 output luma samples. [Two-edge verification receipt](sony-intra8-two-edges.json)

The independent prediction model identifies 12 TL blocks that depend on the upper-left corner, two TR blocks affected by available external upper-right samples, and one BR block affected by incorrectly allowing upper-right samples. These cases include the source's TR vertical-left and BR diagonal down-left modes. [Pinned first-picture software reference](../../reference/sony-first-i-picture.json)

## Reproduce

Run the native first-row test to obtain the private pinned source AU and stock I420 picture. Supply the original header trace and verified FFmpeg 8.0 release archive to this test.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/intra8_two_edges/test_sony_intra8_two_edges.py \
  "$PRIVATE_I8" "$PRIVATE_ROW" "$FFMPEG_HEADER_TRACE" "$FFMPEG_8_SOURCE_ARCHIVE" \
  --verilator "$VERILATOR"
```

The component replay supplies external prediction inputs from stock reference data. The next continuous-row join will drive them with accepted RTL left pixels and the previous-row store, while keeping entropy and reconstruction live through the intervening macroblocks. [Live first-row-boundary receipt](../native_row_cross/sony-native-row-cross.json)
