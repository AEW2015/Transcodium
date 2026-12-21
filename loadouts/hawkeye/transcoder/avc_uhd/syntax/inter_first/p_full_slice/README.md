# Complete first Sony AU3 P slice

This replay uses the first VCL NAL of the original Sony AU3 P picture. Its 23,175-byte RBSP contains 23,170 CABAC bytes starting at byte offset 5. The slice covers MB0 through MB3839, the first 16 full macroblock rows of the UHD picture. There are four embedded intra 8×8 macroblocks at addresses 1023, 2698, 2699, and 2883.

The final native intra block has coded block pattern 31, QP 19, luma modes DC, DC, DC, and vertical, and plane chroma prediction. It reuses the intra predictor, chroma residual, and raster mode history from the [adjacent replay](../intra_adjacent/README.md). The following P macroblocks carry the same slice state to MB3839. The replay checks the RTL’s final positive CABAC terminate response against FFmpeg at 185,357 bits consumed, range 359, and offset 359. It drains all 23,170 CABAC bytes from the original RBSP and verifies the last macroblock's reconstructed pixels.

Use the original camera inputs and a fresh work directory as described in the [preceding replay](../intra_adjacent/README.md).

```sh
python3 test_sony_full_first_p_slice.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The next VCL NAL in the same picture starts at MB3840. Continuing the picture needs a new CABAC initialization at that source slice start, with slice-local syntax and motion availability and absolute picture coordinates for reconstruction.

The [complete-slice receipt](sony-full-first-p-slice.json) records 1,474,560 exact YUV samples and 224 verified intra edge samples at later P entries on each schedule. All 3,836 inter macroblocks together issue 25,814,016 reference reads. The gap-zero and gap-three inter timings are 55,330,860 and 131,648,930 model cycles. The final intra block at MB2883 takes 970 and 1,189 model cycles.
