# Original Sony B AU 1 slice dispatch

The source audit covers all 32,400 macroblocks in the eight original B slices. Every inter macroblock uses unweighted L1 reference 0. The first two slices fit the implemented prediction and residual paths. The third slice introduces an I_8×8 macroblock at MB7931 with CBP 31 and QP 21. The first of 472 coded 4×4 luma residual macroblocks appears at MB8914 with CBP 14 and QP 21. [All-eight-slice source audit](sony-b-picture-source.json)

The second VCL starts at MB3840, picture row 16, with QP 23 and CABAC initial offset 451. Its CABAC payload starts eight bytes into the original RBSP. The first macroblock uses skip context 24 and a zero L1 motion predictor. The first row of the new slice has no top neighbor. The next row uses the top history written by the new slice. The staged RTL clears the CABAC context validity and observation counters on the accepted slice start while retaining the picture coordinates for reference fetching.

Both stall schedules decoded all 7,920 macroblocks of the first two original slices on the same RTL instance. Each matched 3,041,280 prediction samples against instrumented FFmpeg and 3,041,280 reconstruction samples against stock FFmpeg, and checked 55,336,384 reference fetches. Both reproduce the sealed first-slice log byte for byte. Slice 2 consumes 10,961 original CABAC bytes and reaches terminate bin one at bit 87683, range 378, and offset 379. [Two-slice replay receipt](sony-b-dispatch.json)

## Reproduce

Generate the [first-slice oracle and RTL work directory](../b_slice/README.md) and the earlier grid and raster work directories. The picture audit extends the pinned FFmpeg taps and compares all 4,080 macroblocks of the second slice against stock FFmpeg. The dispatch replay uses one Verilator worker and the same RTL instance for both VCLs. The harness serves the sealed L1 picture to the RTL reference-fetch port.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_dispatch
python3 "$base/probe_b_picture.py" "$PICTURE_ORACLE" "$SLICE_ORACLE" \
  "$FIXTURE" "$HEADERS" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_dispatch.py" "$DISPATCH_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$PICTURE_ORACLE" "$GRID_WORK" "$RASTER_WORK" "$SLICE_WORK" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
