# Native Sony P 8×16 partition motion

One live CABAC run decodes Sony P AU 3 macroblocks 0 and 1 through reconstruction, then decodes macroblock 2 through its last motion-vector difference. Both stall schedules match the original macroblock 2 skip and type, all 34 MVD context updates, both signed MVDs and both resulting motion vectors. The first two macroblocks still match all 768 reconstructed samples against unmodified FFmpeg. [Split motion receipt](sony-p-split-motion.json) · [Prior two-macroblock proof](../next/sony-toprow-inter.json)

| 8×16 partition | Reference | Predicted motion | Signed MVD | Final motion | Luma quarter-pixel phase |
| --- | --- | --- | --- | --- | --- |
| Left | L0 ref 0, AU 0 | (−22, +26) | (−21, −8) | (−43, +18) | (1, 2) |
| Right | L0 ref 0, AU 0 | (−43, +18) | (+6, −9) | (−37, +9) | (3, 1) |

The left partition uses macroblock 1 as its neighbor. The right partition then uses the decoded left partition. The last motion bin leaves the CABAC state at 211 bits, range 257 and offset 222. The independent software interpolation model matches all 384 FFmpeg predictor samples for these phases. The RTL replay stops at the motion output because this predictor supports integer and diagonal half-sample luma. FFmpeg observes CBP 29, 8×8 transform and QP 18 after this checkpoint.

## Reproduce

Start with the original [private replay inputs](../reconstruct/README.md). The source oracle and RTL compile with one worker each.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/split/test_sony_p_split.py \
  "$SCRATCH/p-split" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/inter/private-au0-reference.i420" \
  --ffmpeg-archive "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

Use `probe_p_split.py` to build the source oracle separately. Pass its output directory as `--oracle-work` to reuse it in the RTL test.
