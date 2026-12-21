# Native Sony B spatial Direct macroblock

Original Sony B AU 1, POC −2, begins with a coded L1 16×16 macroblock followed by B spatial Direct. One live CABAC decoder consumes the first 23 bytes of the original slice's CABAC payload. Macroblock 0 retires a zero terminate bin and stores its L1 reference ownership and motion. Macroblock 1 bypasses ref-index and MVD syntax, inherits that left L1 reference and motion, and then decodes its own CBP, transform size, QP and residual on the same arithmetic state and context bank. [B spatial Direct receipt](sony-b-spatial-direct.json)

| Original B macroblock | Prediction | Effective motion in quarter-luma units | CBP and transform | QP and delta | Nonzero levels | Bits, range, offset after terminate |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | Coded 16×16, L1 ref 0 | (78, −6) | 23, 8×8 | 19, −4 | 10 | 111, 354, 234 |
| 1 | Spatial Direct inferred as 16×16, L1 ref 0 | (78, −6) | 15, 8×8 | 20, +1 | 9 | 178, 266, 170 |

In both stall schedules the RTL matches all 28 residual block records and 768 predicted plus 768 reconstructed Y, Cb and Cr samples. The reconstructed samples also match unmodified FFmpeg. The test drives a different live reference handle before macroblock 1 and checks that every Direct read still uses the retained L1 handle. Macroblock 1 retires zero MVD context commits. Its post-motion CABAC state is identical to its post-type state.

The inference path covers an unweighted progressive top-row macroblock with one active L1 neighbor, spatial Direct with 8×8 inference enabled, and a collocated intra macroblock. The reference test uses the byte-identical AU 0 surface from the verified full I picture. Additional Direct modes, full inter pictures and Arria 10 throughput remain open. [Full I-picture proof](../../native_picture/sony-native-i-picture.json) · [Two consecutive P macroblocks](../next/sony-toprow-inter.json)

## Reproduce

Use the original private workspace from the [first inter macroblock replay](../reconstruct/README.md). The pinned source oracle and Verilator builds each use one worker.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/direct/test_sony_b_direct.py \
  "$SCRATCH/inter-direct" "$SCRATCH/sony" "$SCRATCH/headers.log" \
  "$SCRATCH/inter/oracle/initial-native-access-units.h264" \
  "$SCRATCH/inter/private-au0-reference.i420" \
  --ffmpeg-archive "$FFMPEG_8_SOURCE_ARCHIVE" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

Use `probe_b_direct.py` to build the source oracle separately. Pass its output directory as `--oracle-work` to reuse it in the RTL test.
