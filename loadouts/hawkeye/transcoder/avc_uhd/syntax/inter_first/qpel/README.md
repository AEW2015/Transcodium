# Native Sony P quarter-pel reconstruction

Sony AU 3 macroblocks 0, 1 and 2 reconstruct from one uninterrupted 34-byte original CABAC window. For macroblock 2, the two decoded 8×16 partitions drive quarter-pel luma interpolation independently against the same L0 AU 0 reference. The joined replay continues through CBP 29, the 8×8 transform, QP 18 and 14 residual block records. The zero terminate bin leaves the original stream at 268 bits, range 478 and offset 209. [Joined quarter-pel receipt](sony-p-split-qpel-reconstruction.json) · [Sealed split-motion proof](../split/sony-p-split-motion.json)

| Macroblock 2 partition | Signed MVD | Final motion in quarter-luma units | Luma phase |
| --- | --- | --- | --- |
| Left 8×16 | (−21, −8) | (−43, +18) | (1, 2) |
| Right 8×16 | (+6, −9) | (−37, +9) | (3, 1) |

Both stall schedules match 1,152 predicted and 1,152 reconstructed Y, Cb and Cr samples, including all 384 reconstructed samples of the split macroblock against the unmodified FFmpeg decode. The driver verifies all 7,424 split macroblock reference requests against the expected tap coordinates, plane and reference handle. Independent directed prediction tests exercise all 16 luma phases at the top left and bottom right of the verified AU 0 surface, including request and output stalls.

The simulation covers three macroblocks of the original P slice. Full inter pictures, Arria 10 timing, and sustained output throughput remain open.

## Reproduce

First run the [split-motion replay](../split/README.md) to create the verified private vectors. Use that replay's scratch directory and the original fixture and I420 reference.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/qpel/test_sony_p_split_qpel.py \
  "$SCRATCH/p-qpel" "$SCRATCH/p-split" "$SCRATCH/sony" \
  "$SCRATCH/inter/private-au0-reference.i420" --verilator "$VERILATOR"
```

The joined and standalone predictor Verilator builds both use one compilation worker.

## Four adjacent luma predictions

The two-stage `avc_uhd_qpel_luma4` datapath accepts a 6×9 edge-clamped reference window and produces four adjacent samples. Its first stage computes each lane’s horizontal six-tap sums and shares neighboring vertical six-tap sums. The second stage rounds the diagonal half samples and combines the appropriate half or integer samples for each quarter-pixel phase. The replay checked all 16 phases across 2,048 deterministic windows, including constant, impulse, clipping and random cases. The two handshake schedules matched 131,072 reference samples each. The unstalled run took 32,770 cycles for 32,768 groups. [Four-lane verification](qpel-luma4-replay.json)

```sh
qt=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/qpel
"$VERILATOR" --cc --exe --build -j 1 --Wall --top-module avc_uhd_qpel_luma4 \
  --Mdir "$QPEL_MODEL" "$qt/avc_uhd_qpel_luma4.sv" "$PWD/$qt/qpel_luma4_tb.cpp"
"$QPEL_MODEL/Vavc_uhd_qpel_luma4"
```

The result covers arithmetic and streaming handshakes with reference windows available. Integrate the packed reference-window reader and row reuse, then measure its delivery to the luma and chroma reconstruction paths on original slices.
