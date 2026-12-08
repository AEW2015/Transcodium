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
