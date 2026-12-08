# Live Sony AU4 coded-to-Direct transition

The original AU4 VCL begins with coded L0 MB0, followed by spatial Direct MB1. The RTL decodes both macroblocks from the original PPS2 CABAC payload on one model instance. It commits the decoded MB0 motion, list and surface handle, then uses that stored left edge with the original AU3 P co-located record for MB1. The test changes the live L0 handle at MB1 admission and checks that reconstruction continues to read the retained AU0 reference. [Coded MB0 control](../b_two_reference_mb0/sony-b-au4-au5-mb0-rtl.json) · [Direct source](../b_two_reference_mb0/sony-b-au4-au5-mb0-source.json)

The test uses actual stock-equal AU0 and AU3 I420 reference captures. It supplies the pinned AU3 co-located motion record at the Direct worker input and checks native CABAC retirement, signed motion, the reference-fetch addresses, native PPS2 residuals and reconstructed pixels. The scope is this progressive first-row transition with one active left reference.

Both stall schedules reproduced the sealed MB0 log and matched 768 I420 samples across MB0 and MB1. MB1 selected the retained AU0 handle and matched 9,728 fetches, the original quarter-pel motion `(-2, 18)`, and five signed coefficients. It retired a terminate-zero bin at bit 121, range 259 and offset 62, leaving the native VCL active for MB2. [Live AU4 RTL receipt](sony-b-au4-live-direct.json)

## Reproduce

Use the oracle and coded MB0 work directories from the [MB0 replay](../b_two_reference_mb0/README.md). Use a fresh `AU4_LIVE_DIRECT_WORK` and the pinned native `AU0_RASTER` and `AU3_RASTER`. The model builds with one worker and runs both stall schedules serially.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_two_reference_live_direct
python3 "$base/test_sony_au4_live_direct.py" "$AU4_LIVE_DIRECT_WORK" "$TWO_REF_MB0_ORACLE" \
  "$FIXTURE" "$HEADERS" "$AU0_RASTER" "$AU3_RASTER" "$TWO_REF_MB0_WORK" \
  "$AU2_VCL1_WORK" "$REENTRY_WORK" "$PREFIX_WORK" "$THIRD_WORK" "$GRID_WORK" \
  "$RASTER_WORK" "$DISPATCH_WORK" "$INTRA_WORK" "$SPAN_WORK" "$LUMA4_WORK" --verilator "$VERILATOR"
```
