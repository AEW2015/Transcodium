# Live native Sony AU4 first row

The first 240 macroblocks of original Sony AU4 continue on one live CABAC instance from the sealed MB0–MB1 boundary. All reference reads use L0 AU0. The spatial Direct path receives the stock-observed AU3 co-located P records and uses the retained left motion and surface handle even while the live L0 handle changes. This covers 115 coded 16×16, three coded 16×8, one coded 8×16, 94 coded spatial Direct and 27 B-skip macroblocks. [Source oracle](sony-b-au4-first-row-source.json) · [Original two-reference source audit](../b_two_reference_source/sony-b-au4-au5-two-reference-source.json)

For the first-row spatial Direct A candidate, the preceding macroblock publishes its top-right motion cell. MB41 is vertically split. Its left partition has quarter-pel motion (-14, 22), while its right partition has (-17, 18), the actual inherited vector of MB42. The older publication logic fails the native signed-motion check at MB42 under both stall schedules. [Old left-edge control](sony-b-au4-first-row-old-left.json)

| Schedule | Verified I420 samples | Model cycles |
| --- | ---: | ---: |
| Zero gaps | 92,160 | 2,453,085 |
| Three-cycle gaps | 92,160 | 5,742,674 |

Both schedules match native CABAC and residual checkpoints, the original samples, and the original MB0–MB1 logs. MB239 leaves the first VCL active at bit 4,722, range 416 and offset 193, with a terminate-zero bin. The source inventory identifies MB242 as the next spatial Direct case, where the available above and diagonal candidates extend the first-row motion rule. [Native AU4 first-row RTL proof](sony-b-au4-first-row-rtl.json)

## Reproduce

Generate the predecessor work directories and select the original AU0 and AU3 I420 captures as described in the [sealed AU4 live replay](../b_two_reference_live_direct/README.md). Keep the predecessor RTL work directories beside the live MB0–MB1 directory so the build can resolve the exact hashed generated inputs. Use fresh private output directories for the oracle, corrected model, and old-edge control.

```sh
python3 probe_au4_first_row.py "$AU4_ROW_ORACLE" "$TWO_REF_MB0_ORACLE" "$TWO_REFERENCE_WORK" "$FIXTURE" \
  --ffmpeg "$FFMPEG"
python3 test_au4_first_row.py "$AU4_ROW_WORK" "$AU4_ROW_ORACLE" "$FIXTURE" "$HEADERS" \
  "$AU4_LIVE_DIRECT_WORK" "$AU0_RASTER" "$AU3_RASTER" --verilator "$VERILATOR"
python3 test_au4_first_row.py "$AU4_ROW_OLD_WORK" "$AU4_ROW_ORACLE" "$FIXTURE" "$HEADERS" \
  "$AU4_LIVE_DIRECT_WORK" "$AU0_RASTER" "$AU3_RASTER" --last 42 --old-left-edge --verilator "$VERILATOR"
```
