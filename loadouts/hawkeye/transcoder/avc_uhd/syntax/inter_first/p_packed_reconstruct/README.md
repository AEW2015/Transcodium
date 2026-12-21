# Packed Sony P prediction and residual reconstruction

`avc_uhd_p_packed_reconstruct` joins the aligned-reference P predictor to the existing inter reconstruction worker. Each accepted group places four adjacent samples in the worker’s macroblock store. The worker then uses the original 8×8 or 4×4 luma inverse scale and transform, original Cb and Cr residuals, and reconstruction clipping. It emits four luma 8×8 chunks followed by four Cb and four Cr 4×4 chunks. The wrapper accepts residual coefficients once the macroblock header has selected the transform. A reference read failure or a pre-header entropy error retires as a single terminal error so downstream logic only sees complete successful macroblocks.

The [simulation receipt](sony-p-packed-reconstruction.json) uses the real original Sony motion partitions, AU0 reference, per-macroblock QPs, PPS weights and signed coefficient levels traced independently in FFmpeg. It checks 35 original AU3 macroblocks, all five supported P prediction shapes and both luma transform sizes. Each schedule matches all 13,440 Y, Cb and Cr output bytes and all 420 reconstruction chunks. The runs use 24,924 and 30,101 model cycles, reading 2,219 aligned reference beats each. The directed checks also cover a failed reference read, a pre-header entropy error and exact retries without a global reset. Residual levels are supplied at the worker interface in this replay.

Use the private original Sony fixture, Annex B prefix, trace headers, AU0 I420 reference and pinned stock oracle from the [remaining-slice replay](../p_inter_luma4_remaining/README.md).

```sh
python3 replay_sony_p_packed_reconstruct.py "$work" "$sony_fixture" "$initial_native_access_units" \
  "$au0_i420" "$picture_oracle_work" --headers "$headers" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The recorded control used the aligned-reference predictor at `21a1884`. Pass `--predictor-sources` with that predictor’s source directory and `--predictor-receipt` with its aligned-reference receipt to reproduce the exact source hashes. The default uses the repository’s current predictor and receipt. The test builds with one compiler worker.
