# Sony AU4 and AU5 coded MB0 and first Direct inputs

The native coded MB0 replay drives both AU0 and AU3 I420 reference inputs. The CABAC macroblock type selects the hardware reference handle. The driver checks every fetch against the pinned geometry and reference ID, then checks prediction samples, native PPS2 residuals, and reconstruction against the stock oracle. The bounded replay leaves the original VCL live at MB1. [Complete source list audit](../b_two_reference_source/README.md)

The separate spatial Direct check uses actual AU3 P co-located motion and the actual leading B left-neighbor motion. It also changes the co-located record to near-zero motion to verify the cause of zero prediction. Its scope is the progressive first row with one active left list and uniform co-located zero decisions.

Both coded MB0 cases passed both stall schedules. AU4 selected AU0 and matched 9,728 fetches, three nonzero PPS2 coefficients, and 384 reconstructed samples. AU5 selected AU3 and matched its two 8×16 vectors, 2,304 fetches, and 384 samples. The first-row Direct logic matched the original AU4 MB1 motion `(-2, 18)` and AU5 MB7 motion `(16, 0)`. Each passed both co-located-metadata controls. [Coded MB0 RTL receipt](sony-b-au4-au5-mb0-rtl.json) · [Directed Direct receipt](sony-b-au4-au5-first-row-direct.json) · [Bounded source trace](sony-b-au4-au5-mb0-source.json)

## Reproduce

Prepare `TWO_REFERENCE_WORK` with the [original two-reference source audit](../b_two_reference_source/README.md) and the work directories from the [AU2 VCL1 decoder replay](../b_au2_first_vcl/README.md). Use fresh output work directories and pass the pinned native AU0 and AU3 I420 files.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_two_reference_mb0
python3 "$base/probe_sony_two_reference_mb0.py" "$TWO_REF_MB0_ORACLE" \
  "$TWO_REFERENCE_WORK" "$FIXTURE" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_two_reference_mb0.py" "$TWO_REF_MB0_WORK" "$TWO_REF_MB0_ORACLE" \
  "$FIXTURE" "$HEADERS" "$AU0_RASTER" "$AU3_RASTER" "$AU2_VCL1_WORK" \
  "$REENTRY_WORK" "$PREFIX_WORK" "$THIRD_WORK" "$GRID_WORK" "$RASTER_WORK" \
  "$DISPATCH_WORK" "$INTRA_WORK" "$SPAN_WORK" "$LUMA4_WORK" --verilator "$VERILATOR"
python3 "$base/test_sony_two_reference_direct.py" "$TWO_REF_DIRECT_WORK" \
  "$TWO_REF_MB0_ORACLE" --verilator "$VERILATOR"
```
