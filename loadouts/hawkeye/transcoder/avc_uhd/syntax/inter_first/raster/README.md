# Two complete rows of the original Sony P slice

One live CABAC decoder reconstructs macroblocks 0–479 of original Sony AU 3 across the first row boundary. Both stall schedules match 184,320 predictor samples, 184,320 reconstructed Y, Cb and Cr samples, and 6,720 residual block records. Reconstruction agrees with unmodified FFmpeg. The second row ends at a zero terminate bin with the original state at 22,994 bits, range 322 and offset 308. [Raster reconstruction receipt](sony-p-raster-reconstruction.json) · [Sealed first-row control](../full_row/sony-p-complete-first-row.json)

| Region | Macroblocks | External reference fetches | Model cycles, gap 0 | Model cycles, gap 3 |
| --- | ---: | ---: | ---: | ---: |
| Row 0 | 240 | 1,296,576 | 2,828,422 | 6,658,680 |
| Row 1 | 240 | 1,557,888 | 3,347,545 | 7,950,567 |

The raster adapter keeps bottom-edge motion records at 4×4 granularity, plus the bottom luma and chroma syntax required for the next row's CABAC contexts. Motion uses the appropriate left, top and diagonal candidates for each partition. Raster-order QP history carries across the boundary independently of left-neighbor availability. The first row matches the sealed control's reference traffic, CABAC context counts and model cycles in both schedules.

Original `P_Skip` at macroblock 277 uses L0 reference index 0 from AU 0, inferred motion (−6, +10) quarter-luma units and QP 19. Both schedules match its 384 predictor-only pixels with zero MVD, header or residual context commits. All reconstruction uses the verified immutable AU 0 I420 surface. Full-picture decode, FPGA timing and host-inclusive throughput remain open.

## First intra boundary in the original slice

The extended native replay continues through macroblock 1022 using the same raster RTL and a single CABAC start. It covers four complete rows and 63 macroblocks of the fifth row, matching 392,832 predicted and 392,832 reconstructed samples per schedule. The exact zero terminate boundary before the next macroblock is 51,410 bits, range 451 and offset 441. [Extended inter-prefix receipt](sony-p-raster-through-mb1022.json)

Macroblock 1023 is the first intra macroblock in this P slice. FFmpeg identifies `I_NxN` with the 8×8 transform, CBP 10 and QP 19. Its previous raster-order QP is 22. Same-slice left, above and above-right neighbors are inter-coded. PPS 3 signals `constrained_intra_pred_flag=0`, so their reconstructed pixels are available to intra prediction. [Stock source boundary](sony-p-next-unsupported.json)

- Dispatch the intra type from the existing P macroblock parser on the same context bank. Decode the 8×8 transform flag, four luma modes and chroma mode, then carry the existing raster QP through intra CBP and residual decoding. Inter neighbors supply the default DC predictor mode for external intra mode prediction. [P macroblock parser](../../avc_cabac_pb_mb_type.sv) · [Intra syntax workers](../../native_first/avc_i_first_mb_entropy.sv)
- Retain or reread bottom and right pixel edges from the current reconstructed surface. Supply above, above-right, above-left and west samples for the first 8×8 block. Forward newly reconstructed internal edges to later blocks in causal order. The existing edge selector handles the unavailable top-right samples of the bottom-right block. [Causal edge selector](../../intra8_two_edges/avc_uhd_intra8_block_edges.sv) · [8×8 luma reconstruction](../../../avc_uhd_intra8_reconstruct.sv)
- Run chroma intra prediction from the current-surface 4:2:0 edges even though this source macroblock has no chroma residual. Publish the new pixels and syntax edges before advancing. Store intra motion neighbors as list-unused separately from unavailable cells for subsequent P prediction and skip inference. [Chroma intra predictor](../../../avc_uhd_chroma_intra_predict.sv)

## Reproduce

Use the original [private replay inputs](../reconstruct/README.md). The pinned FFmpeg oracle and Verilator builds each use one worker.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/raster/test_sony_p_raster.py \
  "$SCRATCH/p-raster" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/inter/private-au0-reference.i420" \
  --ffmpeg-archive "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

`probe_p_raster.py` can build the FFmpeg oracle separately. Pass its output directory as `--oracle-work` to reuse it in the RTL replay.

Add `--count 1023` to verify the longer prefix using the same command. For the source-only boundary report, build the oracle with `probe_p_raster.py --last-row 4` and pass its output directory to `inspect_sony_p_next_branch.py`.
