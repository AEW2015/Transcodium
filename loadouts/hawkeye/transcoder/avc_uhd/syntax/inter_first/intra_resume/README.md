# Resume native P reconstruction after an embedded intra macroblock

The original Sony AU3 replay returns from intra at address 1023 to P 16×16 at address 1024. The intra transfer commits its decoded QP, luma/chroma pattern, and residual-neighbor metadata to the same raster registers. The motion line store distinguishes an intra neighbor present in the slice from a neighbor that is physically unavailable. An intra neighbor has no L0 reference, and its MVD magnitudes are zero. The current-picture pixel store accepts the intra output in its native 8×8 luma and chroma block layout.

The test verifies the embedded intra as it replays the same CABAC stream. The resumed P worker checks all signed motion differences, matching reference locations, original pre-residual predictor samples, residual slots, and final samples against pinned and unmodified FFmpeg. MB1024 uses MVD (−10,+2), effective L0 MV (−20,+24) in quarter-luma units, CBP 23, and QP 19. The 32-bit observation counters preserve full-slice accounting when the number of CABAC bits read and probability-state commits exceeds 65,535. The arithmetic engine and probability updates are shared continuously.

Use a fresh work directory and the original Sony fixture from the [intra handoff recipe](../intra_handoff/README.md). The original handoff maintains its own sealed result and test entry point.

```sh
python3 test_sony_p_intra_resume.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" --count 1680 \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

This is a source-scoped simulation. Later macroblock types, later slices, hardware fit, and sustained frame rate require separate verification.

The [1,680-macroblock receipt](sony-p-intra-resume.json) verifies 656 resumed P macroblocks under each stall schedule. It matches 251,904 predictor samples, 251,904 reconstructed samples, and 9,184 residual slots in the resumed interval. The west edge at MB1024 and the above edge at MB1263 account for 64 additional checks of pixels published by the intra macroblock. The resumed interval issues 4,576,768 reference-surface reads in either schedule and takes 9,784,696 model cycles at gap zero and 23,319,100 at gap three.

The source scan identifies MB2698 at column 58, row 11 as the next reconstruction operation outside this worker. It is I_8x8 at QP 18 with coded block pattern 47. This macroblock has four coded luma blocks, coded DC in both chroma planes, and one coded Cr AC level. The existing 4:2:0 chroma inverse residual worker accepts both DC slots and eight AC slots. The next integration needs to feed it the intra predicted Cb and Cr samples, effective chroma QPs, and active intra Cb and Cr scaling matrices.

The [extended receipt through MB2697](sony-p-intra-resume-through-mb2697.json) preserves the 1,680-macroblock control, including its reference reads, CABAC commits, and cycle counts. The 1,674 resumed P macroblocks match 642,816 predictor samples, 642,816 final samples, and 23,436 residual slots per schedule.

| Configured gap cycles | Resumed P reference reads | Resumed P model cycles |
| ---: | ---: | ---: |
| 0 | 11,313,088 | 24,241,083 |
| 3 | 11,313,088 | 57,683,413 |

Repeat the extended result with the same command above using `--count 2698 --control sony-p-intra-resume.json`. Its source checkpoint at MB2697 terminate is 132,570 consumed bits, CABAC range 420, and offset 404. The next intra handoff, including its signed coefficients and stock CABAC checkpoints, is recorded in the extended receipt.
