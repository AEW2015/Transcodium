# Sony AU3 adjacent intra continuation

The original Sony AU3 slice has adjacent intra 8×8 macroblocks at addresses 2698 and 2699. MB2699 begins at column 59, row 11, and uses four DC luma modes, vertical chroma prediction, coded block pattern 31, and QP 17. Its single nonzero chroma coefficient is a Cr DC level of −1. The decoded mode at MB2698 supplies the nonzero west chroma flag and selects CABAC context 65 at MB2699. The mode store retains each committed intra macroblock's right and bottom luma modes and chroma-mode flag for subsequent macroblocks. Inter neighbors carry DC luma defaults and a clear chroma-mode flag.

The replay consumes the original CABAC stream and checks the decoded modes, residuals, predictors, and reconstruction against FFmpeg. At MB2699 it checks all 32 YUV west samples from MB2698, along with the other causal input samples. After commit it reads back 64 right and bottom samples from real edge storage. At the start of P macroblock 2700, the replay checks the new 32-sample west edge again. The resumed P interval ends at MB2882, before the next intra operation at MB2883.

Use the original inputs from the [coded intra replay](../intra_chroma/README.md) and a fresh work directory. The single-worker replay preserves the sealed source checkpoints and counters through MB2698.

```sh
python3 test_sony_p_intra_adjacent.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The [adjacent intra receipt](sony-p-intra-adjacent-mb2699.json) records 2,883 verified source macroblocks on each schedule. MB2699 takes 941 and 1,137 model cycles at gap zero and gap three, with zero reference-surface reads. The following 183 P macroblocks match 70,272 predictor samples and 70,272 final samples per schedule. They use 1,288,256 reference reads and take 2,751,724 and 6,560,969 model cycles.
