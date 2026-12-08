# First coded inter 4×4 luma in the original Sony B slice

MB8914 uses spatial Direct with unweighted L1 motion (+14, −46) in quarter-luma units. The original CABAC stream selects 4×4 luma, CBP 14, and QP 21. MB8915 immediately returns to 8×8 luma and keeps the live CABAC state. [Original source checkpoints](sony-b-inter-luma4-source.json)

Both Verilator schedules pass MB7920–8915 and preserve the sealed MB7920–8913 log byte for byte. The B adapter uses the shared [P inter 4×4 workers](../p_inter_luma4/README.md) for 26 residual slots and packed reconstruction output. Both schedules match the effective left and top coded-block flags, every coefficient slot, all 384 prediction samples, and all 384 reconstructed samples at MB8914. They also match the 14-slot 8×8 path and all output samples at MB8915. [RTL replay receipt](sony-b-inter-luma4.json)

## Reproduce

Generate the [sealed B source span](../b_intra_span/README.md) through MB8913. The additional oracle continues with the next two original source macroblocks. The RTL replay verifies the sealed MB7920–8913 output and uses one Verilator worker.

```sh
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_inter_luma4
python3 "$base/probe_b_inter_luma4.py" "$LUMA4_ORACLE" "$SPAN_ORACLE" \
  "$FIXTURE" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_inter_luma4.py" "$LUMA4_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$LUMA4_ORACLE" "$GRID_WORK" "$RASTER_WORK" \
  "$DISPATCH_WORK" "$INTRA_WORK" "$SPAN_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
