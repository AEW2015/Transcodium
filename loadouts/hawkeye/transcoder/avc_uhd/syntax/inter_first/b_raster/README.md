# Original Sony B AU 1 across two raster rows

The source oracle follows the same B slice across MB239 and MB240. Both rows use unweighted L1 reference 0. The second row contains 81 spatial Direct macroblocks, including six B-skips, and one four-partition L1 8×8 block. [Source inventory and neighbor checkpoints](sony-b-raster-source.json)

The RTL uses committed right-edge and bottom-edge records for causal motion. At MB240 the left edge is unavailable, and the top and top-right records both supply (+78, −6). At MB242 the left, top, and top-right vectors are (+38, −14), (+78, −6), and (+96, −4). Their component-wise median supplies (+78, −6). At MB479 the right picture boundary makes the top-right neighbor unavailable. The decoder uses the top-left fallback and resolves to (0, −26). All motion values are in quarter-luma units. The reference handle stays available across the row boundary while the driver changes the live handle during inferred motion.

Both Verilator schedules reconstructed all 480 macroblocks from one CABAC start. Each matched 184,320 prediction samples against instrumented FFmpeg and 184,320 reconstruction samples against stock FFmpeg. Each checked 2,289,856 reference fetches. The final terminate checkpoint is bit 18857 with range 358, offset 76, and terminate bin zero. [RTL replay receipt](sony-b-raster.json)

## Reproduce

Generate the camera fixture, reference, and prior staged sources as shown in the [first-row replay](../b_first_row/README.md). Build the two-row oracle from the pinned FFmpeg source archive and compare it with a stock FFmpeg binary.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_raster
python3 "$base/probe_b_raster.py" "$RASTER_ORACLE" "$FFMPEG_8_SOURCE_ARCHIVE" \
  "$PREFIX" "$FIXTURE/packet_manifest.json" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_raster.py" "$RASTER_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$RASTER_ORACLE" "$GRID_WORK" "$FIRST_ROW_WORK" \
  --blocks 480 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
