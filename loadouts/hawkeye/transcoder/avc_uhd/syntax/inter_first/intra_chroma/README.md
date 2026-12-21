# Sony AU3 intra luma and chroma at MB2698

Macroblock 2698 of the original Sony P slice switches to I_8x8 at column 58, row 11. The previous macroblock leaves the same CABAC machine at 132,570 bits consumed, range 420, and offset 404. MB2698 uses transform context 401, luma modes vertical, DC, vertical, DC, and vertical chroma prediction. The decoded coded block pattern is 47. QP is 18 with delta −1. The residual includes both chroma DC blocks and one Cr AC coefficient.

The stage uses the existing H.264 chroma DC and AC inverse reconstruction worker. It converts the row-wise Cb and Cr predictors into 4×4 inputs, supplies the ten native chroma coefficient slots with the intra scaling lists and effective chroma QPs, and assembles the two planes for the current-picture store. The host compares the 75 current-picture input edges, 14 residual slots, and all 384 reconstructed YUV samples. A readback checks 64 right and bottom luma and chroma samples directly from the updated west register and line RAM. The same run retains the [sealed CABAC prefix and inter counters through MB2697](../intra_resume/sony-p-intra-resume-through-mb2697.json).

Run from this directory with the private ingest inputs documented in the [preceding replay](../intra_resume/README.md). Each run uses a fresh work directory and one compiler worker.

```sh
python3 test_sony_p_intra_chroma.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The next macroblock is immediately adjacent. MB2699 is I_8x8 with CBP 31, QP 17, and one nonzero Cr DC level. Its chroma mode context depends on the newly intra-coded west neighbor. Continuing the native raster requires retaining decoded intra modes in addition to the pixel and residual state.

The [MB2698 receipt](sony-p-intra-chroma-mb2698.json) records both successful stall schedules. The added macroblock takes 1,215 model cycles at gap zero and 1,545 at gap three, with zero reference-surface reads. The gap-three run stalls six output cycles. Native CABAC reaches the stock terminate-zero state at 132,690 consumed bits, range 288, and offset 271.
