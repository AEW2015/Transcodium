# Sony AU0 VCL1 reconstruction chunks to a fenced I420 write

The adapter buffers one macroblock. For Intra16 it joins the sixteen coordinate-tagged 4×4 luma blocks into four 8×8 writer chunks. Native Intra8 luma and both 4×4 chroma planes retain their bytes. The adapter checks coverage, coordinates, duplicates and the macroblock end marker, then emits chunks in the writer's four Y, four Cb and four Cr order. It preserves an offered chunk through backpressure until the writer accepts it or reports a terminal failure.

The replay drives **88,176** native-order blocks from the captured first Sony AU0 VCL. The transform log contains 3,508 Intra16 and 332 Intra8 macroblocks. The existing row-aligned RTL writer emits all **46,080** aligned DDR writes for the 3840×256 strip. Every byte matches independent stock I420 in both schedules. [Live PPS capture receipt](../../syntax/native_picture/live_pps/sony-au0-first-vcl-live-pps.json) · [VCL1 writer and fence receipt](sony-au0-vcl1-surface-publication.json)

| Schedule | Slice report cycle | Writes and retired responses | Peak pending responses |
| --- | ---: | ---: | ---: |
| Ready | 410,525 | 46,080 | 1 |
| Separately stalled input, AW, W and B | 492,752 | 46,080 | 8 |

The wrapper reports a successful slice only after both the writer and the decoder retire successfully. Under stalls the test holds decoder completion for at least 37 clocks after the writer fence and checks that no early success is visible. A late decoder failure returns an error even after all strip bytes have been written. Duplicate coordinates and an early decoder failure stop before the first DDR write. A DDR fault drains eight outstanding writes and allows the decoder input to finish without more writes. A same-instance retry then reproduces the complete stock strip.

The fixture replays captured blocks and supplies decoder completion at controlled points. The live successor joins the real parser, decoder and first-slice writer. The all-slice AU0 fence, physical DDR timing, and reference-picture publication remain separate gates. [Live VCL1 successor](../au0_live_publication/README.md)

```sh
ionice -c3 nice -n 19 python3 replay_au0_surface.py \
  "$AU0_LIVE_PPS/complete-gap-3/private-strip.i420" "$PRIVATE_FFMPEG_REFERENCE/stock.i420" \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$AU0_VCL1_SURFACE" --verilator "$VERILATOR"
```

Use the private output of the [live PPS replay](../../syntax/native_picture/live_pps/README.md) and a fresh writer output directory.
