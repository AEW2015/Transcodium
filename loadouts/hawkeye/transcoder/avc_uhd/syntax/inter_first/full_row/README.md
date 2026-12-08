# Complete first row of original Sony P AU 3

One live CABAC decoder reconstructs all 240 macroblocks in the first 16-pixel row of the original UHD P picture. Both stall schedules match all 92,160 predictor samples, 92,160 reconstructed Y, Cb and Cr samples, and 3,360 residual block records. Reconstruction agrees with unmodified FFmpeg. The last source terminate bin is zero and leaves the arithmetic state at 11,660 bits, range 508 and offset 391. [Full-row receipt](sony-p-complete-first-row.json) · [Source inventory](../row/sony-p-row-source-inventory.json)

| Modeled gap | Row cycles | External reference requests | Edge-clamped requests |
| --- | ---: | ---: | ---: |
| 0 | 2,828,422 | 1,296,576 | 312 |
| 3 | 6,658,680 | 1,296,576 | 312 |

The sole `P_8x8` at macroblock 210 uses four 8×8 L0 subpartitions. The decoder retires four subtype context updates and 33 MVD context updates before reconstructing its 384 samples. The other 239 macroblocks use the three rectangular partition types. The full-row bench checks that the first 210 macroblocks reproduce the sealed control's motion and residual context counts and reference traffic. [Rectangular control receipt](../row/sony-p-row-rectangular-reconstruction.json)

## Requirements for the next row

The original second row covers macroblock addresses 240–479. It shares the first slice's CABAC arithmetic, context bank and QP history. The first macroblock is `P_L0_L0_16x8`, and the only `P_Skip` in that row is address 277. The second slice starts at address 3,840. All eight original AU 3 slices signal one L0 reference and `disable_deblocking_filter_idc=1`. Keep the verified AU 0 I420 surface available through reference reads and write the output to a separate current surface. [Source headers and next-row requirements](sony-p-next-row-requirements.json)

Retain the bottom-edge motion, reference and absolute-MVD records at 4×4 granularity, together with skip status and bottom-edge luma and chroma syntax. The next row needs top and top-right motion candidates and the top-left fallback. Its left neighbor becomes unavailable at address 240, while the previous raster-order QP carries across the row boundary. The decoder also needs P_Skip motion inference and predictor-only reconstruction at address 277. Full-picture decode, FPGA timing and hardware throughput remain open.

## Reproduce

Run the [rectangular replay](../row/README.md) with `--ffmpeg-archive` to create the verified inventory and private oracle. Then run the full-row join with the same source inputs.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/full_row/test_sony_p_full_row.py \
  "$SCRATCH/p-full-row" "$SCRATCH/p-row" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/inter/private-au0-reference.i420" "$SCRATCH/p-row/oracle" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"

python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/full_row/inspect_sony_p_next_row.py \
  "$SCRATCH/headers.log" "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/sony-p-next-row-requirements.json" --ffmpeg "$FFMPEG"
```
