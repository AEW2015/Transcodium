# Native Sony B 16×8 L1 split and following Direct

The joined RTL replay reconstructs macroblocks 0–10 of original Sony B AU 1 from a single 102-byte CABAC window. Both stall schedules matched 4,224 prediction samples and 4,224 reconstructed Y, Cb, and Cr samples. The reconstruction matched unmodified FFmpeg, and each schedule checked 40,704 reference fetches. [Native split and Direct replay](sony-b-split.json)

Macroblock 9 uses two L1 16×8 partitions. The top partition decodes MVD (−1, +5) and uses MV (+63, −16), while the bottom decodes MVD (−44, −13) and uses MV (+20, −34), in quarter-luma units. The two right-edge motion records commit together on macroblock retirement. Macroblock 10 uses spatial Direct and inherits the top edge and retained L1 surface for both halves. The test changes the live L1 handle at Direct admission, and checks zero MVD context updates on macroblock 10. The original stream remains live after its terminate bin at bit 814, range 478, and offset 382. [Source inventory](../b_next/sony-b-next-inventory.json)

## Reproduce

Generate the source inventory and the nine-block private replay workspace as shown in the [previous B run](../b_next/README.md). Use that run’s `REPLAY_WORK` as `PRIOR_REPLAY_WORK`. The split replay checks the prior staged RTL hashes and reuses its input prefix and reference surface.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_split/test_sony_b_split.py \
  "$SPLIT_WORK" "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$ORACLE_WORK" "$PRIOR_REPLAY_WORK" \
  --blocks 11 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
