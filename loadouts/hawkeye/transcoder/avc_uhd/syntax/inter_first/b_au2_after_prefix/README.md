# Sony AU2 after the first intra macroblock

This bounded replay starts at the original first VCL of Sony AU2 and uses the pinned AU0 reference surface. It follows the live CABAC and neighbor state through two I_8×8 macroblocks and their original inter successors. The source tap covers MB0–532 and reproduces the earlier MB0–291 source rows. [Original source tap](sony-b-au2-reentry-source.json) · [Sealed first prefix](../b_au2_source/README.md)

| Address | Original syntax | Causal check |
| ---: | --- | --- |
| 291 | I_8×8, CBP 37, QP 21 | Top, west and corner samples from already reconstructed macroblocks |
| 292 | Coded L1 inter | First intra west edge and live CABAC return |
| 531 | I_8×8, CBP 7, QP 21 | Top pixels and luma/chroma mode history committed by MB291 |
| 532 | Spatial Direct skip | Second intra west edge and live CABAC return |

Both stall schedules matched 204,672 I420 samples across all 533 macroblocks and preserved the exact prior MB0–291 regression trace. MB531 used the stored top luma mode word `0x0022` and chroma context 65 from the earlier intra macroblock. Each inter successor read 32 samples from its intra west edge. The active VCL is ready at MB533 after the original terminate-zero checkpoint at bit 13008, range 382, and offset 322. [Native RTL replay](sony-b-au2-reentry-rtl.json)

## Reproduce

Prepare `PREFIX_ORACLE` and `PREFIX_WORK` with the [sealed AU2 prefix replay](../b_au2_source/README.md). Use fresh `REENTRY_ORACLE` and `REENTRY_WORK` directories. The source probe and Verilator build each use one worker.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_au2_after_prefix
python3 "$base/probe_sony_b_au2_reentry.py" "$REENTRY_ORACLE" "$PREFIX_ORACLE" \
  "$FIXTURE" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_au2_reentry.py" "$REENTRY_WORK" "$REENTRY_ORACLE" \
  "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$PREFIX_WORK" \
  "$THIRD_WORK" "$GRID_WORK" "$RASTER_WORK" "$DISPATCH_WORK" "$INTRA_WORK" \
  "$SPAN_WORK" "$LUMA4_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
