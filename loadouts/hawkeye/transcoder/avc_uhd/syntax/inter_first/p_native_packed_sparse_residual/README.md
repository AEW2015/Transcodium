# Sparse residual reconstruction for native Sony P slices

The inter worker uses the live CABAC coded flag to detect uncoded chroma DC records and AC blocks. An uncoded DC record writes four zeros to the selected plane’s DC store. An uncoded AC block adds the properly rounded DC residual to its prediction and clips the result to eight bits. A coded chroma block continues through the inverse transform. For coded luma 8×8 blocks, the luma worker scales through the last nonzero raster coefficient and clears the unused tail of the transform input.

The replay checks each shortcut against the original CABAC residual flags and signed coefficient levels. It also checks all eight native slice boundaries, the reconstructed UHD raster, prediction samples and reference traffic against the [uncoded-luma control](../p_native_packed_zero_luma/sony-native-p-picture-zero-luma8.json). The test records full-picture and per-VCL timings under each of the existing reference memory profiles.

All three runs in the [candidate receipt](sony-native-p-picture-sparse-residual.json) match 12,441,600 stock FFmpeg I420 bytes. Each run skips 3,525,737 trailing luma coefficient scales, clears 40,528 uncoded chroma DC vectors and bypasses 257,350 uncoded chroma AC blocks. Every run still issues 1,708,745 aligned reference beats. The longer ordered-refill run consumes all four read credits.

| Zero-based VCL | Control timing, zero gaps | Control timing, three-cycle gaps | Ordered refills, three-cycle gaps |
| ---: | ---: | ---: | ---: |
| 0 | 1,732,422 | 2,721,830 | 3,423,970 |
| 1 | 1,650,481 | 2,767,860 | 3,514,232 |
| 2 | 1,909,911 | 2,972,002 | 3,670,154 |
| 3 | 2,099,287 | 3,196,402 | 3,838,018 |
| 4 | 2,093,101 | 3,215,590 | 3,889,594 |
| 5 | 1,590,344 | 2,703,631 | 3,501,743 |
| 6 | 1,654,463 | 2,729,068 | 3,434,084 |
| 7 | 1,490,400 | 2,584,236 | 3,308,796 |
| Whole picture | 14,220,409 | 22,890,619 | 28,580,591 |
| Model cycles saved | 9,173,255 | 8,993,756 | 8,993,756 |

At 125 MHz, the longest ordered-refill slice finishes 280,406 cycles below the 4,170,000-cycle target and 16,656 cycles below the 32 picture/s budget. The 3,889,594-cycle slice gives an ideal eight-instance bound of 32.14 pictures/s with independent reference service. The serial ordered-refill model gives 4.37 pictures/s.

Use the original Sony fixture, header trace, verified Annex B prefix, original AU0 I420 reference and pinned stock oracle from the [four-credit replay](../p_native_packed_credits/README.md). Pass the uncoded-luma full-picture receipt as the control.

```sh
python3 replay_native_p_sparse_residual.py "$work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" "$zero_luma_picture_receipt" \
  --ffmpeg "$ffmpeg" --verilator "$verilator"
```

Pass the 8249313 snapshot through `--predictor-sources` and `--predictor-receipt` to reproduce the recorded packed predictor dependencies. The runner uses one compiler worker and one RTL instance per memory profile.
