# Sony AU4 and AU5 reference-list audit

AU4 and AU5 occupy presentation indices 3 and 4. Their original slice headers activate one entry in each reference list, use spatial Direct, select PPS 2, and initialize CABAC at QP 25. Stock FFmpeg yields both required reference rasters from the same original prefix. L0 entry 0 selects AU0 at signed POC 0. L1 entry 0 selects AU3 at signed POC 3. The audit binds the reference bytes to their respective I and P RTL reconstruction receipts. [Native AU4/AU5 evidence](sony-b-au4-au5-two-reference-source.json)

| AU | L0 macroblocks | L1 macroblocks | Intra macroblocks | First L0 macroblock | First L1 macroblock |
| ---: | ---: | ---: | ---: | --- | --- |
| 4 | 32,390 | 7 | 3 | MB0, 16×16 | MB27572, 16×16 |
| 5 | 16 | 32,384 | 0 | MB24700, 8×16 | MB0, 8×16 |

Every inter macroblock in this pair uses one reference list. The detailed source audit validates the list index and reference POC for every 4×4 cell. It records signed quarter-pel motion and hashes the native CABAC and reference records per VCL. It verifies all 16 positive CABAC terminators and their original byte counts. AU4 starts with L0 at quarter-pel motion `(-2, 18)`. AU5 starts with two L1 partitions whose vectors are `(3, -4)` and `(8, -3)`. The receipts describe original decoder source behavior and provide the reference and syntax inputs for the later RTL replay.

## Reproduce

Use the original Sony `FIXTURE` and `HEADERS`, the [AU2 picture source logs](../b_au2_picture/README.md), the pinned AU0 I420 reference, and the [assembled AU3 raster](../p_same_instance_picture/README.md). Use a fresh `TWO_REFERENCE_WORK` directory. The audit assembles the original first six Annex-B access units from their manifest byte offsets, checks stock DPB and I420 hashes, and instruments a private copy of the cached FFmpeg source with one build worker.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_two_reference_source
python3 "$base/audit_sony_b_two_reference.py" "$TWO_REFERENCE_WORK" \
  "$AU2_PICTURE_ORACLE" "$FIXTURE" "$HEADERS" "$REFERENCE" "$AU3_RASTER" \
  --ffmpeg "$FFMPEG"
```
