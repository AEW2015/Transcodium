# Sony intra-slice macroblock scheduler

`avc_i_slice_macroblock_scheduler.sv` handles one progressive I slice with contiguous raster addresses. The default geometry is 240 × 135 macroblocks. The caller accepts the `setup` transaction after its arithmetic decoder and context bank initialize for the slice. Route the resulting macroblock address, transform-size permission, and same-slice neighbor availability to the existing I-slice syntax and reconstruction transactions. Fetch coded-block, prediction, and transform metadata only for available neighbors.

During macroblock work the scheduler forwards each accepted arithmetic command and response. The macroblock transaction owns lookup and writeback of its CABAC contexts. Report a macroblock retired after the context writebacks and reconstruction have completed. The scheduler accepts a last arithmetic response on the same cycle as retirement and waits for any outstanding response before issuing its own contextless terminate command. A zero reply advances to the next raster address. A one reply completes the slice. The caller consumes the resulting slice completion before admitting a fresh slice and its independently initialized CABAC state.

A bad slice start, wrong retirement address, backend error, or a zero end flag at the final picture address completes with an error code. `abort_slice` cancels a pending slice. On error, the caller discards the partial work and recovers the arithmetic and input streams before acknowledging completion and starting another slice.

The Sony replay derives each range from its native `first_mb_in_slice`, the next slice start, and the original picture boundary. It drives a modeled end flag at those boundaries. It checks all 939,600 macroblock coordinates and neighbor sets across the original 232 I slices with stalls, plus a directed non-row-aligned slice and eight fault/recovery sequences. A separate two-slice synthetic test sends actual arithmetic termination commands for initialized code offsets that produce both zero and one. [Verification receipt](sony-i-slice-scheduler.json)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/slice/test_sony_i_slice_scheduler.py "$WORK" \
  "$CLIP" "$SONY_ANNEXB/packet_manifest.json" "$FFMPEG_HEADER_TRACE"
```
