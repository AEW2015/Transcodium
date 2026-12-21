# Live Sony P/B motion-vector differences and prediction

The simulation starts on the original CABAC bytes of the first B and P slices. It decodes skip, macroblock type, and signed horizontal and vertical motion-vector differences with one arithmetic decoder and one context bank. The bench checks skip and type arithmetic and every MVD context commit against the independent original-slice replay. The MVD worker covers the context-coded magnitude, bypass escape, and bypass sign. Its two neighbor inputs carry the sums of absolute same-list MVDs, each saturated to eight bits. [Independent source oracle](../sony-first-inter.json)

At the first macroblock, the reference index is implied and the predicted motion vector is zero. The native hardware MVD therefore feeds motion prediction directly. The simulation serves its reference reads from the exact RTL I picture and checks Y, Cb, and Cr predictor outputs against FFmpeg before residual addition. Both the immediate and three-cycle stall runs matched all 768 samples. [Simulation receipt](sony-live-mvd-motion.json) · [Native RTL I picture](../../native_picture/sony-native-i-picture.json)

| Original source | Hardware MVD, quarter-luma units | Post-MVD bits, range, offset | MVD context commits | Matched samples | Reference reads |
| --- | --- | --- | --- | --- | --- |
| B AU 1, L1 ref 0 | (78, −6) | 36, 296, 188 | 16 | 384 | 9,728, with 992 clamped |
| P AU 3, L0 ref 0 | (0, 0) | 13, 398, 187 | 2 | 384 | 384 |

## Reproduce

Use the private native Annex B fixture, the prior P/B vectors, the private FFmpeg predictor probe, and the private native RTL I420 frame. The script checks the pinned source and reference inputs, generates the joined test harness in a new work directory, and records the compiled source hashes. [Prior P/B replay](../../pb-mb-type-result.json) · [FFmpeg predictor probe](../README.md)

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/mvd/test_sony_live_mvd.py \
  "$PRIVATE_MVD" "$SONY_ANNEXB" "$PRIVATE_TYPE/pb-first-macroblocks.txt" \
  "$PRIVATE_INTER" "$PRIVATE_I_PICTURE" --verilator "$VERILATOR"
```

This gate covers MB 0 of the two source slices through prediction. The remaining native reconstruction stages are inter coded pattern, transform-size flag, QP delta, residual decode and addition, and comparison of reconstructed pixels. The slice-window harness finishes after the MVD. Reference-handle acquisition, subsequent macroblocks, and board execution remain separate gates.
