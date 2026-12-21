# Original Sony AU2 first VCL

The source tap covers all 3,840 macroblocks in the first VCL. It reproduced the earlier MB0–532 evidence and matched the same source region against unmodified FFmpeg. The first VCL uses the pinned AU0 surface, three I_8×8 macroblocks and the existing L1/Direct inter paths. It has zero inter macroblocks with coded 4×4 luma. [Complete first-VCL source](sony-b-au2-first-vcl-source.json)

MB1967 is the third original I_8×8. It uses luma modes `[8, 0, 2, 6]`, chroma mode 0, CBP 47 and QP 24. MB1968 returns to coded L1 inter and the original terminate-zero state of bit 41669, range 319 and offset 91. The VCL ends at MB3839 with the original positive terminator at bit 76642, range 332 and offset 333. [Prior live reentry](../b_au2_after_prefix/README.md)

Both stall schedules matched 756,096 samples through MB1968 and 1,474,560 samples through the complete VCL. Each verified the original MB0–532 trace, all three intra west-edge readbacks, and bottom-edge readbacks at MB771 and MB2207. The positive terminator drained all 9,581 original CABAC bytes. [Third intra and successor receipt](sony-b-au2-through-third-intra.json) · [Complete first-VCL RTL receipt](sony-b-au2-first-vcl-rtl.json)

## Reproduce

Prepare the decoder oracle and model work directories from the [AU2 two-intra replay](../b_au2_after_prefix/README.md). Use fresh `AU2_VCL1_ORACLE` and `AU2_VCL1_WORK` directories. The source build and Verilator build each use one worker. The RTL runner compares the earlier sealed trace before verifying the third intra, checks its inter successor, and checks that all 9,581 original CABAC bytes retire at the native positive terminator.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_au2_first_vcl
python3 "$base/probe_sony_b_au2_first_vcl.py" "$AU2_VCL1_ORACLE" "$REENTRY_ORACLE" \
  "$FIXTURE" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_au2_first_vcl.py" "$AU2_VCL1_WORK" "$AU2_VCL1_ORACLE" \
  "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$REENTRY_WORK" "$PREFIX_WORK" \
  "$THIRD_WORK" "$GRID_WORK" "$RASTER_WORK" "$DISPATCH_WORK" "$INTRA_WORK" \
  "$SPAN_WORK" "$LUMA4_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

`--through-third` can bound a separate run at MB1968 for local diagnosis.
