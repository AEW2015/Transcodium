# Native Sony AU2 B source requirements

AU2 occupies presentation slot 1. The original timestamps are PTS 1001 and DTS 1001 at a time base of 1/30000. Its eight original VCLs use slice QP 24, CABAC initialization 0, spatial Direct and unweighted prediction. The source audit records each untouched CABAC byte window and its distinct initial arithmetic offset. [AU2 inventory](sony-b-au2-source.json)

The original IDR AU0 is the sole short-term reference across AU2. Both default active list heads select AU0, whose local I420 surface matches the prior native I reconstruction hash and the stock decode from the same prefix. AU2 is a non-reference picture. [Native reference-picture verification](../../../reference/comparison.json)

The stock macroblock map covers all 32,400 positions. It found six intra macroblocks, beginning at MB291 in the first VCL, and 30 inter 8×8 grids. The detailed stock tap matched MB0–291 and identified native MB291 as I_8×8 with luma modes `[2, 0, 2, 0]`, chroma mode 2, CBP 37 and QP 21. MB0–290 use the existing L1/Direct paths. The remaining source still needs detailed per-block and positive terminator evidence. [Detailed source prefix](sony-b-au2-prefix-source.json)

The native RTL replay starts at MB0 with the original CABAC byte window and stays on the same decoder instance through MB291. The two stall schedules each matched 112,128 reconstructed I420 samples and 1,302,656 reference fetches. At MB291 the intra worker verified all 75 causal input samples and committed 64 output edge samples. It retired the original terminate-zero checkpoint at bit 8119, range 259, and offset 148, with MB292 ready to continue. [Native RTL prefix](sony-b-au2-prefix-rtl.json)

## Reproduce

Use the private `FIXTURE`, `PREFIX`, `HEADERS` and `REFERENCE` from the original Sony B replay. Use a fresh `AU2_WORK` directory. The source audit runs stock FFmpeg with a single decoder thread and records hashes and geometry counts for the local source.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_au2_source
python3 "$base/audit_sony_b_au2.py" "$AU2_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" --ffmpeg "$FFMPEG"
python3 "$base/probe_sony_b_au2_prefix.py" "$AU2_PREFIX_ORACLE" \
  "$LATER_ORACLE" "$FIXTURE" "$HEADERS" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_au2_prefix.py" "$AU2_PREFIX_WORK" \
  "$AU2_PREFIX_ORACLE" "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" \
  "$THIRD_WORK" "$GRID_WORK" "$RASTER_WORK" "$DISPATCH_WORK" \
  "$INTRA_WORK" "$SPAN_WORK" "$LUMA4_WORK" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

Generate `LATER_ORACLE` and the prerequisite work directories with the [source-pinned AU1 VCL replay](../b_later_vcls/README.md). The AU2 probe copies the sealed FFmpeg build and runs `make -j1`. The bounded RTL replay uses one Verilator worker. `--inter-only` selects MB0–290 for an isolated checkpoint bisect.
