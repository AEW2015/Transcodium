# Complete third VCL of original Sony B AU 1

The third original VCL starts at MB7920 in picture macroblock row 33 and ends at MB11999. Its 4,080 macroblocks include the I_8×8 handoff at MB7931 and ten coded inter 4×4 luma macroblocks. MB11640–11642 exercise consecutive 4×4 blocks. The source oracle matches the complete reconstructed region against stock FFmpeg and records the native positive terminate bin at bit 101458, range 365, and offset 366. [Complete third-slice source audit](sony-b-full-third-vcl-source.json)

Both Verilator stall schedules matched 1,566,720 reconstructed samples against stock FFmpeg and checked 28,518,240 reference fetches. All ten 4×4 blocks matched their 26 residual slots and the effective left and top coded-block flags. The RTL consumed all 12,683 original CABAC bytes and retired the positive terminate bin at MB11999. Both runs reproduced the sealed MB7920–8915 log byte for byte. [Complete RTL replay](sony-b-full-third-vcl.json)

## Later original VCLs

| Slice | First MB | Picture MB row | Initial CABAC offset | First inter partition | Coded inter 4×4 MBs |
| --- | ---: | ---: | ---: | --- | ---: |
| 4 | 12000 | 50 | 451 | 16×16 | 207 |
| 5 | 16080 | 67 | 450 | 16×16 | 174 |
| 6 | 20160 | 84 | 451 | 16×16 | 39 |
| 7 | 24240 | 101 | 502 | 8×16 | 28 |
| 8 | 28320 | 118 | 453 | 16×16 | 14 |

Each later VCL starts at picture column zero with slice QP 23 and the original CABAC payload at RBSP byte 8. The source audit found unweighted L1 reference 0 throughout these 20,400 inter macroblocks, with 462 coded inter 4×4 luma macroblocks. The inventory records the native CABAC bounds, partition shapes, and consecutive 4×4 runs for later replay. [Later-slice source inventory](sony-b-later-vcls.json)

## Reproduce

Generate the [native B inter 4×4 source and replay workspace](../b_inter_luma4/README.md) and its pinned predecessor workspaces. The complete third VCL reuses the inter4 RTL and checks the native termination and byte drain with one Verilator worker.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_full_third_vcl
python3 "$base/probe_b_full_third.py" "$THIRD_ORACLE" "$LUMA4_ORACLE" \
  "$FIXTURE" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/inventory_b_later_vcls.py" "$THIRD_ORACLE"
python3 "$base/test_sony_b_full_third.py" "$THIRD_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$THIRD_ORACLE" "$GRID_WORK" "$RASTER_WORK" \
  "$DISPATCH_WORK" "$INTRA_WORK" "$SPAN_WORK" "$LUMA4_WORK" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
