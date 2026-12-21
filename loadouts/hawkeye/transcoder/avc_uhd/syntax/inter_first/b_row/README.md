# Original Sony B first-row inventory and native prefix

The source inventory covers all 240 macroblocks in the first row of original Sony B AU 1 and matches the reconstructed samples from unmodified FFmpeg. Every block uses unweighted L1 reference 0. The row has 214 16×16 blocks, 14 16×8 splits, 11 8×16 splits, and one 8×8 macroblock. The first 8×16 starts at MB17. The first macroblock with no residual is MB30, and the lone 8×8 macroblock and B-skip are at MB32 and MB167. [First-row inventory](sony-b-first-row-inventory.json)

One uninterrupted native CABAC replay reconstructs macroblocks 0–16 before the first 8×16. Both stall schedules matched 6,528 prediction samples and 6,528 reconstruction samples, and checked 53,120 reference fetches. This extends the verified [16×8 and Direct sequence](../b_split/README.md) to a 130-byte original window ending at bit 1037, arithmetic range 330, and offset 220. [Native row-prefix replay](sony-b-first-row-replay.json)

## Reproduce

Use the prior nine-block `REPLAY_WORK` from the [B L1 replay](../b_next/README.md) as `PRIOR_REPLAY_WORK`.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first
python3 "$base/b_next/probe_sony_b_next.py" "$ROW_ORACLE" "$FFMPEG_8_SOURCE_ARCHIVE" \
  "$PREFIX" "$FIXTURE/packet_manifest.json" --blocks 240 --ffmpeg "$FFMPEG"
python3 "$base/b_row/test_sony_b_row.py" "$ROW_REPLAY" "$FIXTURE" "$HEADERS" "$PREFIX" \
  "$REFERENCE" "$ROW_ORACLE" "$PRIOR_REPLAY_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
