# Complete third Sony AU3 P slice

This replay begins at the native CABAC restart at MB7920 and runs through MB11999, covering the original third VCL NAL at picture macroblock rows 33–49. It uses the original 24,846-byte CABAC payload and checks its positive terminator against FFmpeg.

The third slice contains 21 coded inter luma 4×4 macroblocks. For each macroblock, the test checks the four effective left and above coded-block flags against the original coefficient trace. A neighboring 8×8 transform contributes its coarse coded groups to the two corresponding 4×4 edge positions. A neighboring 4×4 transform contributes the actual per-block flags. This slice has six measured left-to-4×4 and three above-to-4×4 dependencies between coded 4×4 blocks.

The replay retains the [MB8674 proof](../p_inter_luma4/sony-p-inter-luma4-mb8674.json) and its sealed prefix measurements. Later 4×4 cases exercise signed coefficients, motion predictor samples, and output reconstruction while consuming the same live CABAC session.

Use the original fixture and access units from the [slice restart replay](../p_slice_restart/README.md). A single-worker run can build a detailed stock oracle from the pinned FFmpeg archive.

```sh
python3 test_sony_third_p_slice.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The [complete third-slice receipt](sony-p-complete-third-slice.json) records 4,080 macroblocks and 1,566,720 exact predictor and reconstructed samples in each schedule. Both runs checked 21 west and 15 above reads from precise 4×4 edge state, accepted all 24,846 original CABAC bytes, and retired the positive terminator at 198,765 bits, range 494, offset 495. They each used 25,057,664 reference reads. The gap-zero and gap-three runs took 54,024,288 and 128,092,890 model cycles.
