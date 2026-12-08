# Original Sony B AU 1 first slice

The original first slice covers macroblocks 0–3839 across 16 rows. The source inventory matches the reconstructed samples from stock FFmpeg. Every inter block uses unweighted L1 reference 0. The slice includes 1,441 spatial Direct macroblocks, including 184 B-skips, and 382 macroblocks with chroma-only residuals. MB32, MB303, and MB3147 each use four coded L1 8×8 subtypes. [Source inventory](sony-b-slice-source.json)

Both Verilator schedules decoded all 3,840 macroblocks from one 13,674-byte original CABAC window. Each matched 1,474,560 prediction samples against instrumented FFmpeg and 1,474,560 reconstruction samples against stock FFmpeg. Each checked 26,004,416 reference fetches. The original final terminate bin is one at bit 109389, range 494, and offset 495. [Full-slice replay](sony-b-slice.json)

The replay extends the [two-row RTL proof](../b_raster/README.md) using the original CABAC start and the same raster neighbors. The test harness serves the sealed L1 picture to the RTL reference-fetch interface. Its trace counters are 32 bits so the full-slice bit position and cumulative context updates remain visible past 65,535.

## Reproduce

Use the camera fixture and source workspaces from the [two-row replay](../b_raster/README.md) and its oracle. The full-slice oracle extends the verified FFmpeg taps and checks all 16 rows against stock FFmpeg. The RTL replay uses one Verilator worker.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_slice
python3 "$base/probe_b_slice.py" "$SLICE_ORACLE" "$RASTER_ORACLE" "$PREFIX" \
  "$FIXTURE/packet_manifest.json" "$HEADERS" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_slice.py" "$SLICE_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$SLICE_ORACLE" "$GRID_WORK" "$RASTER_WORK" \
  --blocks 3840 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
