# Copy uncoded 8×8 luma predictions in the native packed Sony P path

The native residual controller supplies a coded flag with each accepted coefficient record. The candidate records the flags for the four luma 8×8 slots. An uncoded slot sends the stored predictor through the existing reconstruction output handshake. A coded slot continues through inverse scaling and the inverse transform. Chroma and 4×4 luma use their existing workers.

The test runs the whole original Sony AU3 picture and checks every accepted copy against the source-coded flags, every source pixel, all native CABAC slice starts and positive terminate bins, and the reconstructed raster under three memory profiles. The separate timing records capture exact elapsed cycles and copied slots for all eight VCLs. Each run verifies that the packed reference reads and CABAC context counts match the earlier [four-credit full-picture control](../p_native_packed_credits/sony-native-p-picture-credits4.json).

Each run in the [candidate receipt](sony-native-p-picture-zero-luma8.json) copies 59,948 uncoded luma blocks and matches all 12,441,600 UHD I420 bytes. The aligned reference count remains 1,708,745 beats. The nine-to-thirteen-cycle refill profile consumes all four read credits.

| Zero-based VCL | Uncoded 8×8 copies | Control, zero gaps | Control, three-cycle gaps | Ordered refills, three-cycle gaps |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 6,156 | 2,889,010 | 3,857,970 | 4,560,110 |
| 1 | 8,741 | 2,769,175 | 3,863,544 | 4,609,916 |
| 2 | 7,034 | 3,094,232 | 4,133,358 | 4,831,510 |
| 3 | 6,609 | 3,263,414 | 4,337,434 | 4,979,050 |
| 4 | 7,162 | 3,234,907 | 4,334,258 | 5,008,262 |
| 5 | 8,182 | 2,738,007 | 3,828,307 | 4,626,419 |
| 6 | 7,366 | 2,815,671 | 3,868,700 | 4,573,716 |
| 7 | 8,698 | 2,589,248 | 3,660,804 | 4,385,364 |
| Whole picture | 59,948 | 23,393,664 | 31,884,375 | 37,574,347 |
| Model cycles saved | | 4,136,412 | 4,076,464 | 4,076,464 |

At 125 MHz and 32 pictures/s, the model has a 3,906,250-cycle UHD picture budget. The longest VCL in each profile implies an ideal eight-instance ceiling of 38.30, 28.82 and 24.96 pictures/s. That calculation assumes independent reference service for each VCL at the modeled rate.

Use the original Sony fixture, header trace, initial Annex B access units, AU0 reference and stock oracle from the [four-credit replay](../p_native_packed_credits/README.md). Pass its complete-picture receipt as the baseline.

```sh
python3 replay_native_p_zero_luma.py "$work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" "$credits4_picture_receipt" \
  --ffmpeg "$ffmpeg" --verilator "$verilator"
```

Use `--predictor-sources` and `--predictor-receipt` with the 8249313 snapshot to reproduce the recorded predictor source hashes. The runner uses one compiler worker and one RTL instance per memory profile.
