# AVC CABAC macroblock skip flag

`avc_cabac_mb_skip.sv` issues the P/B `mb_skip_flag` decision. A neighbor contributes one when it is both available in the slice and coded. The P context index starts at 11 and the B index starts at 24. The caller supplies the two neighbor flags and serves the context lookup. The result returns the macroblock address, skip bin and updated context in one ready/valid transfer. Commit the skip flag and context together before issuing the next dependent macroblock. Unsupported slice types and failed arithmetic responses return an error and suppress the context update. [ITU-T H.264 §9.3.3.1.1.1 and Table 9-34](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-200305-S%21%21PDF-E&lang=s&type=items#page=203)

The synthetic bench runs all 128 combinations of P/B slice type encodings, neighbor inputs and returned decision bins. It also covers lookup, command and result backpressure, unsupported slice types, invalid responses and in-flight reset.

```sh
cd loadouts/hawkeye/transcoder/avc_uhd/syntax
SCRATCH=$(mktemp -d)
"$VERILATOR" --cc --exe --build --Wall --top-module avc_cabac_mb_skip \
  --Mdir "$SCRATCH/obj" avc_cabac_mb_skip.sv "$PWD/mb_skip_tb.cpp"
"$SCRATCH/obj/Vavc_cabac_mb_skip"
```

The independent source oracle decodes the original Sony MP4 in stock FFmpeg, joins the decoded macroblock maps to the manifest by display PTS, and extracts the first macroblock of every P/B slice. All 3,248 Sony slice-start macroblocks were coded. FFmpeg distinguishes a skipped B macroblock (`d`) from a coded direct B macroblock (`D`). The generated vectors include the first eight original CABAC bytes, header QP and init ID, and expected stock skip flag for the joined entropy replay. Keep the vectors and decoder log in private scratch. [FFmpeg 6.1.1 macroblock debug map](https://github.com/FFmpeg/FFmpeg/blob/n6.1.1/libavcodec/mpegutils.c#L96-L118) · [Stock oracle result](stock-skip-result.json)

```sh
python3 prepare_sony_skip.py "$SONY" "$SONY_FIXTURE" "$INGRESS_REPLAY" \
  "$SCRATCH/sony-skip" --ffmpeg "$FFMPEG"
```

`SONY_FIXTURE` and `INGRESS_REPLAY` come from the native AVC packaging and replay commands. [Ingress replay](../ingress/README.md)

## Coded P/B macroblock type

`avc_cabac_pb_mb_type.sv` continues from `mb_skip_flag=0` on the same arithmetic engine and context bank. It returns the slice-specific table value, partition count and luma width and height, and two partition prediction modes. Mode codes 1, 2 and 3 indicate list 0, list 1 and bidirectional prediction. Mode 4 indicates direct inference without coded reference indices or motion-vector deltas. Mode 5 and `result_subtypes` identify four 8×8 submacroblocks whose modes follow in `sub_mb_type`. The embedded intra escape returns the 0–25 intra type separately from the P/B table value and preserves I16×16 prediction mode and coded-block fields. [ITU-T H.264 Tables 7-13 and 7-14](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202108-S%21%21PDF-E&lang=e&type=items#page=124)

The joined feeder, CABAC bank, skip and type replay verified 928 P and 2,320 B first coded macroblocks from the original Sony clip. The independent oracle checks exact table values, bits consumed, and final range and offset. Stock FFmpeg supplies the displayed partition shape and available aggregate prediction directions at the same PTS and address. Of the 3,248 source macroblocks, 62 reach the `sub_mb_type` boundary. The 2,528 directed cases cover every P/B coded type reachable by the CABAC binarization, all first-context neighbor combinations, mixed B partitions and the embedded intra branches. [P/B type replay receipt](pb-mb-type-result.json)

```sh
python3 verify_pb_mb_type.py "$SONY_FIXTURE" "$SCRATCH/sony-skip/vectors.txt" \
  "$SCRATCH/sony-skip/ffmpeg-mb.log" "$SCRATCH/sony-pb-type" --verilator "$VERILATOR"
```

`avc_cabac_sub_mb_type.sv` continues from the P_8×8 or B_8×8 result and decodes the four `sub_mb_type` values in macroblock partition order. It returns a packed type, prediction direction, count, width and height for each submacroblock. A B direct descriptor carries the table-defined 4×4 direct geometry. The reconstruction caller applies `direct_8x8_inference_flag` during reference derivation. [ITU-T H.264 Tables 7-17 and 7-18](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202108-S%21%21PDF-E&lang=e&type=items#page=130)

The `--subtypes` replay continues the same joined engine and context bank through all 62 Sony subtype handoffs. An independent CABAC oracle checked all 248 descriptors and the exact post-subtype bit position, range and offset. Stock FFmpeg confirms the containing 8×8 macroblock class. Its aggregate B_8×8 debug character does not give individual subpartition directions. Directed testing covers all 57,634 four-slot sequences for both raw encodings of P and B. [P/B subtype replay receipt](pb-sub-mb-type-result.json)

```sh
python3 verify_pb_mb_type.py "$SONY_FIXTURE" "$SCRATCH/sony-skip/vectors.txt" \
  "$SCRATCH/sony-skip/ffmpeg-mb.log" "$SCRATCH/sony-pb-subtypes" --verilator "$VERILATOR" --subtypes
```

## I-slice macroblock type

The [Sony intra-slice scheduler](slice/README.md) sequences these macroblock transactions in raster order, retains CABAC state between macroblocks, and sends the contextless termination command after each retirement. Its source-header replay verifies all 232 original I-slice ranges with modeled termination replies. The arithmetic sentinel separately verifies real zero and one termination bins.

`avc_cabac_i_mb_type.sv` decodes the I-slice `mb_type` from the neighbor-selected first CABAC context, the I_PCM termination bin and the I16×16 suffix. I_NxN returns type 0, I16×16 returns types 1–24 with its prediction mode and coded-block pattern, and I_PCM returns type 25. For I_NxN, the parser also decodes `transform_size_8x8_flag` when enabled by the PPS. Each context-coded decision's state update must transfer before the next bin is requested. I_PCM hands the caller control at the PCM sample boundary. [ITU-T H.264 Table 7-11](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-202108-S%21%21PDF-E&lang=e&type=items#page=122)

The joined Verilator replay matched 232 first macroblocks from the original Sony I slices. Stock FFmpeg independently classified 143 as I16×16 and 89 as I_NxN. An arithmetic oracle checked the normalized types, the 89 8×8 transform flags, CABAC bits consumed, final range and final offset. The joined replay covers both prefetched bits and continuation transfers. Directed testing exercised all 26 types and both optional transform flag outcomes over all neighbor input combinations, plus a rejected arithmetic response. [I-slice replay receipt](i-mb-type-result.json)

```sh
python3 verify_i_mb_type.py "$SONY_FIXTURE" "$INGRESS_REPLAY" \
  "$SCRATCH/sony-skip/ffmpeg-mb.log" "$SCRATCH/sony-i-mb" --verilator "$VERILATOR"
```

## I-macroblock prediction, coded block pattern and QP

`avc_cabac_i_pred.sv` follows the type stage on the same arithmetic decoder and context bank. It decodes each I_NxN previous-mode flag and its three remainder bins when required, derives the prediction from available external and already decoded internal neighbors, and returns a 4×4 raster of luma mode nibbles. An 8×8 prediction mode fills its four constituent nibbles. For I16×16, the luma mode comes from `mb_type` and this stage reads only the chroma mode. The joined Sony replay matched 356 I8×8 luma modes and 232 chroma modes to the arithmetic oracle. The bench also checks the I4×4 scan, neighbor substitution and all four chroma modes in 37 directed cases. [Prediction replay receipt](i-pred-result.json)

`avc_cabac_i_cbp_qp.sv` follows prediction. It reads I_NxN luma/chroma coded-block patterns and accepts the embedded patterns from I16×16. It reads `mb_qp_delta` for every I16×16 and for I_NxN with a nonzero pattern, while a zero-pattern I_NxN inherits QPY without consuming a delta bin. The signed delta updates the previous eight-bit QPY modulo 52. The joined replay kept one context bank from type through prediction and CBP/QP. Its 232 QPY values match the stock FFmpeg macroblock QP table at the same PTS and address. [ITU-T H.264 CBP and QP context derivation](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-H.264-200305-S%21%21PDF-E&lang=s&type=items#page=204) · [CBP/QP replay receipt](i-cbp-qp-result.json)

```sh
"$FFMPEG" -nostats -nostdin -hide_banner -loglevel repeat+debug -xerror \
  -copyts -threads 1 -debug qp+mb_type -i "$SONY" -map 0:v:0 \
  -vf showinfo=checksum=0 -fps_mode passthrough -f null - \
  2>"$SCRATCH/sony-mb-qp.log"
python3 verify_i_mb_type.py "$SONY_FIXTURE" "$INGRESS_REPLAY" \
  "$SCRATCH/sony-mb-qp.log" "$SCRATCH/sony-i-cbp-qp" --verilator "$VERILATOR" --qp
```

This replay ends at the first macroblock's residual syntax. It records a bounded private bitstream window and arithmetic state at that boundary for residual testing.
