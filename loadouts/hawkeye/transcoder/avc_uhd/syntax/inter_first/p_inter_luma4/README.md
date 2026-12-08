# Sony AU3 coded inter luma 4×4 at MB8674

The live replay begins at the original row-aligned VCL restart, MB7920, using its source CABAC payload. It follows the sealed P decoder through MB8673 and decodes the first coded inter luma 4×4 macroblock at MB8674. The target is P16×8 with coded block pattern 47 and QP 19.

The 4×4 luma entropy worker receives the four effective coded-block flags on each side. At this target the west flags are all clear and the above flags are all set. The raster history supplies these flags from the earlier reconstructed macroblocks. The luma worker emits 16 coefficient slots, followed by the existing ten 4:2:0 chroma residual slots. Reconstruction uses the original PPS inter luma 4×4 scaling matrix and packs the sixteen reconstructed blocks into the four established 8×8 luma chunks. That layout keeps the existing edge and chroma interfaces.

Use the private original inputs and the pinned picture oracle from the [slice restart replay](../p_slice_restart/README.md). If the oracle needs rebuilding, run [probe_p_picture.py](../p_slice_restart/probe_p_picture.py) with the pinned FFmpeg archive and native access-unit prefix.

```sh
python3 test_sony_p_inter_luma4.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" \
  --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The [live replay receipt](sony-p-inter-luma4-mb8674.json) records 755 exact native macroblocks in each stall schedule. MB8674 matches all 26 residual slots, 384 motion predictor samples and 384 reconstructed samples. It takes 5,638 model cycles at gap zero and 12,459 at gap three, with 2,304 reference reads in each case. The sealed 754-macroblock prefix retains its reference traffic, context commits, and cycle totals.
