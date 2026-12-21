# Original Sony B slice 3 through MB8913

From the third native VCL, both Verilator schedules decode MB7920–8913 across the first five rows of that slice. Each matches 381,312 inter prediction samples and 381,696 reconstructed samples against the corresponding FFmpeg oracles, and checks 7,017,408 reference fetches. Both schedules reproduce the sealed MB7920–7951 replay log byte for byte. [Expanded RTL replay](sony-b-intra-span.json)

The model verifies all 64 subsequent edge reads from I_8×8 MB7931. MB7932 reads its west edge and MB8171 reads its top edge. The original CABAC window contains 2,942 bytes and reaches bit 23531 with range 280, offset 242, and terminate bin zero. The next original macroblock, MB8914, switches to coded inter 4×4 luma. [Source boundary](sony-b-intra-span-source.json)

## Reproduce

Generate the [original intra and continuous VCL proof](../b_intra/README.md). The expanded source audit uses the same camera prefix, and the RTL replay uses the exact sealed intra modules and vector with one worker.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_intra_span
python3 "$base/probe_b_intra_span.py" "$SPAN_ORACLE" "$INTRA_ORACLE" \
  "$FIXTURE" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_intra_span.py" "$SPAN_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$SPAN_ORACLE" "$GRID_WORK" "$RASTER_WORK" \
  "$DISPATCH_WORK" "$INTRA_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
