# Native Sony B L1 run with quarter-pel motion

A continuous CABAC replay reconstructs macroblocks 0–8 of original Sony B AU 1 from one 89-byte source window. The replay uses the existing L1 syntax and spatial Direct resolver, followed by the full-phase quarter-pel predictor and residual reconstruction. Both stall schedules matched 3,456 predicted samples and 3,456 reconstructed Y, Cb, and Cr samples. The reconstructed pixels matched unmodified FFmpeg. Each schedule checked the reference ID and coordinates for 36,224 fetches. [Native replay receipt](sony-b-l1-run.json)

Macroblocks 2 and 4 inherit the previous macroblock’s L1 motion and surface, with zero MVD context updates. Macroblocks 3 and 5–8 decode their own signed MVDs. Macroblock 5 uses vertical half-pel motion and macroblock 8 uses vertical quarter-pel motion in the luma prediction. The tested window ends after macroblock 8 at bit 706, arithmetic range 482, and offset 330. [12-macroblock source inventory](sony-b-next-inventory.json)

Macroblock 9 is the first split in this window. Its two L1 16×8 partitions use (+63, −16) for the top and (+20, −34) for the bottom in quarter-luma units. Macroblock 10 uses spatial Direct and selects the top edge motion (+63, −16). This next branch needs to retain both right-edge partitions for later motion prediction. [Source inventory](sony-b-next-inventory.json)

## Reproduce

Use the original source workspace and the pinned FFmpeg source archive from the [earlier B spatial Direct replay](../direct/README.md). `PREFIX` is the exact four-access-unit Annex B window and `REFERENCE` is the verified native AU 0 UHD I420 surface.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_next
python3 "$base/probe_sony_b_next.py" "$ORACLE_WORK" "$FFMPEG_8_SOURCE_ARCHIVE" \
  "$PREFIX" "$FIXTURE/packet_manifest.json" --blocks 12 --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_run.py" "$REPLAY_WORK" "$FIXTURE" "$HEADERS" "$PREFIX" \
  "$REFERENCE" "$ORACLE_WORK" --blocks 9 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
