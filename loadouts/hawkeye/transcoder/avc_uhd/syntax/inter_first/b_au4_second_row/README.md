# Native Sony AU4 raster spatial Direct

The replay continues the same original AU4 CABAC instance through the second row. Coded motion at MB240 and MB241 uses the retained first-row state. Spatial Direct then reads the left, above, and diagonal motion cells from the same raster state. The cells carry a reference-list bit. The single-L0 path accepts matching L0 candidates, carries the retained AU0 surface handle, and applies genuinely co-located AU3 P metadata to the zero-motion decision. [Sealed original first row](../b_au4_first_row_prefix/sony-b-au4-first-row-rtl.json) · [Original two-row source probe](sony-b-au4-second-row-source.json)

MB242 uses A (-14, 22), B (-18, 22), and C (-18, 22), all in signed quarter-pel units. It produces (-18, 22) and retires a terminate-zero decision at bit 4,799, range 451 and offset 104. At MB260, the RTL reads A (4, 34), B (-30, 18), and C (22, 38), producing (4, 34). Using zero for C would produce (0, 18). The replay compares the individual retained RTL candidates against the independent FFmpeg spatial trace. These blocks exercise above-right selection.

Both stall schedules matched 184,320 I420 samples across MB0–479. The second row added 108 coded 16×16, seven coded 16×8, five coded 8×16, 85 coded Direct, and 35 B-skip macroblocks. Every one of its 120 spatial candidate records matched the stock trace. The first VCL remains active after MB479 at CABAC bit 9,046, range 508, offset 30 and a terminate-zero bin. [Native RTL receipt](sony-b-au4-second-row-rtl.json)

| Stall schedule | Two-row model cycles | Second-row model cycles |
| --- | ---: | ---: |
| Zero gaps | 5,194,593 | 2,741,508 |
| Three-cycle gaps | 12,202,299 | 6,459,625 |

## Reproduce

Use the original fixture, the pinned AU0 and AU3 captures, and the generated work directories from the [first-row replay](../b_au4_first_row_prefix/README.md). Keep those generated RTL work directories beside the first-row work directory. Use a fresh directory for each replay.

```sh
python3 probe_au4_second_row.py "$AU4_ROW2_ORACLE" "$AU4_ROW_ORACLE" "$TWO_REFERENCE_WORK" \
  "$FIXTURE" --ffmpeg "$FFMPEG"
python3 test_au4_second_row.py "$AU4_ROW2_WORK" "$AU4_ROW2_ORACLE" "$FIXTURE" "$HEADERS" \
  "$AU4_ROW_WORK" "$AU0_RASTER" "$AU3_RASTER" --verilator "$VERILATOR"
```
