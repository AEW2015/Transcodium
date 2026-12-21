# Original Sony P row and mixed-partition reconstruction

The first macroblock row of original P AU 3 contains 240 macroblocks. The pinned FFmpeg probe captures each macroblock's partition type, transform size, coded pattern, quantizer and arithmetic boundaries. The inventory checks the reconstructed row against unmodified FFmpeg. [Source inventory](sony-p-row-source-inventory.json)

| Macroblock type | Original row | Live RTL replay |
| --- | ---: | ---: |
| `P_L0_16x16` | 165 | 146 |
| `P_L0_L0_8x16` | 36 | 32 |
| `P_L0_L0_16x8` | 38 | 32 |
| `P_8x8` | 1 | 0 |

One uninterrupted CABAC stream reconstructs macroblocks 0–209. Both stall schedules match 80,640 predictor samples, 80,640 reconstructed Y, Cb and Cr samples, and 2,940 residual block records. The replay checks 3,029 signed-motion context updates and all 1,126,912 modeled reference fetch addresses per schedule. The last verified zero terminate bin leaves the original arithmetic state at 10,432 bits, range 414 and offset 281. [Reconstruction receipt](sony-p-row-rectangular-reconstruction.json)

The mixed-partition motion worker retains the upper and lower right-edge motion and MVD magnitudes of the preceding macroblock. It uses the current upper partition and the preceding lower edge for the second 16×8 partition. The same quarter-pel filter chooses the second motion by row for 16×8 and by column for 8×16. The joined replay also covers earlier source cases, chroma AC and macroblocks with zero coded pattern. [Sealed quarter-pel milestone](../qpel/sony-p-split-qpel-reconstruction.json)

Macroblock 210 is the row's sole `P_8x8`. Its four L0 subpartitions are each 8×8, with chroma-only CBP 16 and one nonzero level. Completing the row requires the four subtype transactions and a motion-neighbor grid for the four 8×8 partitions. The subsequent 29 macroblocks reuse the verified rectangular types. Later rows require top and top-right neighbor state. Arria 10 timing and throughput remain separate acceptance work.

## Reproduce

Start with the original [private replay inputs](../reconstruct/README.md). The source oracle and RTL each build with one worker. The default run ends at the first unsupported type. Use `--count` for a shorter rectangular prefix.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/row/test_sony_p_row.py \
  "$SCRATCH/p-row" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/inter/private-au0-reference.i420" \
  --ffmpeg-archive "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

Use `probe_p_row.py` to build the source oracle separately. Pass its output directory as `--oracle-work` to reuse it in the RTL test.
