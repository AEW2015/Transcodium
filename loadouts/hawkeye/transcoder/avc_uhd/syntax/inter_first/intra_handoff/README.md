# Sony P-slice intra handoff

The original Sony A7C AU3 starts with 1,023 inter and skip macroblocks. At address 1023 (column 63, row 4), the same P slice switches to an `I_NxN` macroblock with an 8×8 transform. CABAC keeps the same feeder, arithmetic state, and probability contexts while the intra syntax workers take ownership. The intra workers decode the transform flag, luma and chroma modes, coded block pattern, QP delta, all residual blocks, and the terminate-zero bin. The prior [inter raster receipt](../raster/sony-p-raster-through-mb1022.json) remains independently reproducible.

The intra edge store captures right and bottom samples from accepted RTL reconstruction output. It uses the already reconstructed current picture to supply above, above-right, west, and corner samples. The test compares all 75 edge samples to the unmodified FFmpeg output without sending these stock samples into RTL. The intra luma worker reconstructs each 8×8 block in causal order using the active PPS intra luma scaling list. For this macroblock, chroma uses vertical prediction and has no coded residual. The test compares all 384 resulting YUV420 samples and all 14 residual slots under two stall schedules.

| Native checkpoint | Bits consumed | Range | Offset |
| --- | ---: | ---: | ---: |
| Prior macroblock terminate | 51410 | 451 | 441 |
| Embedded intra type | 51416 | 256 | 206 |
| Transform flag, context 401 | 51417 | 500 | 412 |
| Luma and chroma modes | 51427 | 316 | 214 |
| Coded block pattern, 10 | 51432 | 270 | 23 |
| QP 19, delta −3 | 51438 | 356 | 355 |
| Residual finished | 51458 | 500 | 16 |
| Terminate zero | 51458 | 498 | 16 |

The four luma modes are DC, vertical, DC, and vertical. The two nonzero scan levels are +2 at luma block 1, scan 0, and −1 at luma block 3, scan 9. The existing FFmpeg probe captures the coded block pattern checkpoint in the table. The RTL check pins the post-QP state and the decoded pattern together.

Run from this directory with the same private ingest outputs and pinned FFmpeg release used by the [raster replay](../raster/README.md). Use a fresh work directory for each run.

```sh
python3 test_sony_p_intra8.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The run ends at MB1023. MB1024 is P 16×16 and uses its newly intra-coded left neighbor. Continuing needs an explicit same-slice intra motion-neighbor state, retention of the intra CBP and QP state, and publication of the intra right and bottom pixels to the current-picture edge store. The reconstruction entry point covers prediction-only chroma for this native case. Full-frame decode, synthesis, and hardware throughput remain open.
