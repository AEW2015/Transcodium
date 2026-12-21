# Consecutive native Sony P macroblocks

The replay decodes macroblocks 0 and 1 of the original P slice in AU 3, POC 3. Both consume one 22-byte original CABAC window continuously. The zero end-of-slice bin from macroblock 0 leaves the arithmetic decoder and context bank running. The next macroblock starts with the stored left edge, prior QP and motion state. The reference reads use the byte-identical AU 0 surface from the complete native I-picture proof. [Consecutive P macroblock receipt](sony-toprow-inter.json) · [First inter macroblock receipt](../reconstruct/sony-native-inter-reconstruction.json)

| Original P macroblock | Prediction | Motion difference, quarter-luma units | CBP and transform | QP and delta | Nonzero levels | Bits, range, offset after terminate |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | L0 ref 0, 16×16 | (0, 0) | 15, 8×8 | 18, −3 | 9 | 89, 442, 210 |
| 1 | L0 ref 0, 16×16 | (−22, +26) | 15, 8×8 | 18, 0 | 7 | 174, 264, 189 |

The second macroblock uses context 12 for the skip decision and context 400 for the transform size, with its neighbors sourced from the first macroblock. It inherits QP 18 and uses the previous QP delta to select the quantizer context. Across both the unstalled and three-cycle gap schedules, the test compares all 28 residual records and 768 predicted plus 768 reconstructed Y, Cb and Cr samples. The reconstructed pixels also match an independent decode with unmodified FFmpeg.

The source oracle identifies original B AU 1 macroblock 1 as coded B Direct, with skip bin zero. The joined RTL milestone covers the two original P macroblocks. B Direct motion derivation, full inter slices, and Arria 10 board verification remain open.

## Reproduce

Start with the original private workspace from the [first macroblock replay](../reconstruct/README.md). Pass its native fixture, source header trace, bounded original Annex B prefix and verified AU 0 surface. The oracle and Verilator compile with one worker each.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/next/test_sony_inter_toprow.py \
  "$SCRATCH/inter-toprow" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/inter/private-au0-reference.i420" \
  --ffmpeg-archive "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

`probe_next_inter.py` can build the source oracle separately. Pass its output directory as `--oracle-work` to reuse those results in the RTL replay.
