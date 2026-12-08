# Native Sony B rectangular L1 prediction through MB29

The joined RTL replay reconstructs macroblocks 0–29 of original Sony B AU 1 from one 215-byte CABAC window. Both stall schedules matched 11,520 prediction samples and 11,520 reconstructed Y, Cb, and Cr samples, and each schedule checked 104,576 reference fetches. The reconstruction matched unmodified FFmpeg. The final terminate bin lands at bit 1714 with arithmetic range 422 and offset 271. [Native rectangular replay](sony-b-rect.json)

Macroblock 17 uses two L1 8×16 partitions. The left partition decodes MVD (+12, +9) and uses MV (+25, −32). The right partition predicts from the left partition and decodes MVD (+7, +6) to use MV (+32, −26). All values are in quarter-luma units. The right partition supplies both retained motion records. Macroblock 18 uses spatial Direct and inherits that motion and its retained L1 surface with zero MVD context commits. The replay also covers the original 16×8 split at MB9. The differential records every original MVD context commit, including a repeated saturated-state update at MB29. [Original first-row inventory](../b_row/sony-b-first-row-inventory.json)

The next macroblock, MB30, has coded block pattern zero. The next distinct partition type in the first row is 8×8 at MB32.

## Reproduce

Generate `ROW_ORACLE` as shown in the [first-row inventory procedure](../b_row/README.md) and `SPLIT_WORK` as shown in the [16×8 replay procedure](../b_split/README.md). The rectangular replay verifies the reused staged sources and the previously sealed CABAC prefix before running.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_rect/test_sony_b_rect.py \
  "$RECT_WORK" "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$ROW_ORACLE" "$SPLIT_WORK" \
  --blocks 30 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
