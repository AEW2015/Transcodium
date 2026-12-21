# Intra16×16 luma residual syntax

`avc_cabac_i16_dc_map.sv` decodes the progressive luma DC block of an Intra_16×16 macroblock, category 0. It requests significant flags at `105 + scan_index` and last flags at `166 + scan_index`. The request sequence ends when a last flag is set. If it reaches position 15, significance and last are inferred there. The result includes a 16-bit significance mask, the last scan position, and a nonzero count. [H.264, sections 7.3.5.3.3 and 9.3.3.1.3](https://www.itu.int/rec/T-REC-H.264)

When `in_coded_known` is low, the module requests `coded_block_flag` using the same-slice left and top neighbor conditions. An unavailable neighbor or an available PCM neighbor contributes one. An available I16 neighbor contributes its luma DC coded flag. Other available neighbors contribute zero. If the caller already decoded the flag, set `in_coded_known` and supply `in_coded`. A zero flag returns an empty mask. [H.264, section 9.3.3.1.9](https://www.itu.int/rec/T-REC-H.264)

`avc_cabac_i16_ac_map.sv` uses the same request engine for the progressive luma AC blocks, category 1. It uses `120 + scan_index` and `181 + scan_index` through AC index 13 and infers significance and last at index 14. The output mask uses bits 0–14 for full 4×4 zigzag positions 1–15. Bit 15 is zero and `out_last` is AC-relative. The CBF context is `89 + left_condition + 2*top_condition`. An unavailable or PCM neighbor contributes one. For other neighbors, supply the containing transform block's resolved presence and coded flag. Drive `in_coded_known` when the caller already has the coded flag. [H.264, sections 9.3.3.1.3 and 9.3.3.1.9](https://www.itu.int/rec/T-REC-H.264)

`avc_cabac_i16_luma_ac.sv` schedules all sixteen luma AC blocks in H.264 8×8 quadrant order. It retains each completed block's coded flag for internal neighbors and accepts the already-resolved flags at the two macroblock edges. It sends map and level requests to one shared CABAC engine and streams inverse-scanned coefficients with the coded flag, significance mask and block index. [Full luma replay receipt](original-i16-luma.json)

`avc_cabac_chroma420_residual.sv` schedules the two progressive 4:2:0 DC blocks and both four-block AC groups. It derives internal coded-block contexts from each previously decoded chroma block and accepts the resolved coded flags at the macroblock edges. Category 3 covers chroma DC at positions 0–3 and category 4 covers chroma AC at scan positions 1–15. [Chroma replay receipt](original-i16-chroma.json)

`avc_cabac_i16_macroblock420.sv` joins luma DC, luma AC, and chroma on one CABAC command stream. Its first coefficient vector contains the inverse-scanned luma DC levels. It then emits logical block indices 1–16 for luma AC, 17–18 for Cb and Cr DC, and 19–26 for chroma AC. The caller supplies the coded patterns and resolved edge flags, commits each CABAC context update, and owns slice recovery after an error. [Continuous macroblock receipt](original-i16-macroblock.json)

`avc_cabac_i16_dc_level.sv` decodes one nonzero signed level. The default DC configuration uses context base 227 and permits up to 15 predecessor levels. Set `CATEGORY1_AC=1` for AC context base 237 and up to 14 predecessors. Submit coefficients from the map in reverse scan order. For each coefficient, supply the counts of earlier decoded levels with magnitude one and greater than one in this block. The module issues the context-coded prefix, the bypass escape suffix when needed, and the bypass sign. It returns a signed 16-bit level and reports overflow or an invalid earlier count as an error. Reset the counts at each block boundary. [H.264, sections 9.3.2 and 9.3.3.1.3](https://www.itu.int/rec/T-REC-H.264)

`avc_cabac_luma8_residual.sv` uses the progressive category 5 significance and last contexts, decodes signed levels in reverse scan order, and returns the four 8×8 coefficient blocks in TL/TR/BL/BR order. The luma coded pattern supplies the four coded-block flags for progressive 4:2:0. `avc_cabac_i8_macroblock420.sv` then routes the common 4:2:0 chroma residuals through the same CABAC request port. The wrapper emits indices 0–3 for luma, 4–5 for Cb and Cr DC, and 6–13 for chroma AC. `avc_uhd_intra8_slice_luma.sv` applies the original scaling list and prediction modes, using earlier RTL pixels as internal block edges at the row-aligned slice start.

Each module permits one bin request at a time. Map requests are context-coded. The level module identifies context-coded or bypass requests with `bin_req_mode`. The shared arithmetic and context engine must commit the context update for each successful regular reply before serving the next request. On a backend error, the module reports an error for the current block or coefficient. The caller owns CABAC slice recovery.

## Reproduce the comparisons

Use Python 3.11, Verilator, Make, and a C++ compiler. Use a new directory for each output. Pass `--verilator` if the tool is outside `PATH`.

```sh
residual=loadouts/hawkeye/transcoder/avc_uhd/residual
python3 "$residual/test_i16_dc_map.py" "$MAP"
python3 "$residual/test_i16_dc_map.py" "$AC_MAP" --ac
python3 "$residual/test_i16_dc_map.py" "$LEVEL" --level
python3 "$residual/test_original_i16_dc.py" "$SONY" "$QP_SEAMS" "$SOFTWARE_ORACLE" \
  --clip "$CLIP" --ffmpeg "$FFMPEG"
python3 "$residual/test_original_i16_ac.py" "$SONY_AC" "$QP_SEAMS" "$SOFTWARE_ORACLE" "$SONY_ANNEXB"
python3 "$residual/test_original_i16_luma.py" "$SONY_LUMA" "$CLIP" "$SONY_ANNEXB" \
  "$QP_SEAMS" "$SOFTWARE_ORACLE" "$SONY/normalized-levels-with-pps.json" "$FFMPEG_HEADER_TRACE" \
  --ffmpeg "$FFMPEG"
python3 "$residual/test_original_i16_chroma.py" "$SONY_CHROMA" "$CLIP" "$SONY_ANNEXB" \
  "$QP_SEAMS" "$SOFTWARE_ORACLE" "$SONY/normalized-levels-with-pps.json" "$FFMPEG_HEADER_TRACE" \
  --ffmpeg "$FFMPEG"
python3 "$residual/test_original_i16_macroblock.py" "$SONY_MB" "$CLIP" "$SONY_ANNEXB" \
  "$QP_SEAMS" "$SOFTWARE_ORACLE" "$SONY/normalized-levels-with-pps.json" "$FFMPEG_HEADER_TRACE" \
  --ffmpeg "$FFMPEG"
python3 "$residual/test_original_i8_macroblock.py" "$SONY_I8" "$CLIP" "$SONY_ANNEXB" \
  "$QP_SEAMS" "$I_SYNTAX_VECTORS" "$FFMPEG_HEADER_TRACE" "$FFMPEG_SOURCE_DIR" \
  --ffmpeg "$FFMPEG"
```

The synthetic map test checks every DC and AC mask, 512 neighbor and coded-block combinations per category, and errors at each request position of a dense block. The level test covers the entire signed 16-bit nonzero range, all 136 valid predecessor-count combinations, and error and overflow cases. All run with and without stalls. [DC map receipt](i16-dc-map.json) · [AC map receipt](i16-ac-map.json) · [DC level receipt](i16-dc-level.json)

The original comparison takes private post-QP seams from the I macroblock header replay and independent residual oracle data. It seeds a test-only copy of the existing RTL arithmetic decoder with each seam's range and offset. The CABAC RTL consumes the remaining original source bits, with contexts initialized from slice QP. It drives the map and level stages and compares CBF, significance, all 1,787 nonzero levels from 143 I16 slice starts, bit consumption, and final arithmetic state. The `normalized-levels.json` output contains only verified levels and block identity. `scan_to_raster` maps each 4×4 scan index to its raster position. Optional `--clip` matches the original slice PPS IDs by access unit and first macroblock and emits `normalized-levels-with-pps.json` for inverse DC verification. Both source tails and decoded level vectors stay in private scratch. [Original Sony residual receipt](original-i16-dc.json)

The first-block AC replay uses the same private seams and verified post-DC arithmetic states. The RTL matched CBF, significance, last position, all 502 signed coefficients, 2,642 consumed bits, and final arithmetic state for the first AC block of every one of the 143 original I16 slice starts, including four empty blocks. Both stall patterns passed. Use the private Annex B fixture from [prepare_native_avc.py](../../../tests/p5-avc-ingress/prepare_native_avc.py) as `SONY_ANNEXB`. The runner verifies and extends two exhausted windows from their original packets. Its private `normalized-levels.json` lists AC-relative scan levels. [Original Sony AC receipt](original-i16-ac.json)

The full luma replay extended each original slice tail from the verified Annex B fixture. It matched all 8,185 signed AC levels and 39,918 consumed bits across 2,288 blocks. All four coded-block contexts occurred. The joined pixel RTL matched all 36,608 pre-deblocking luma pixels against stock FFmpeg using native PTS. Both unstalled and stalled runs passed. [Full luma replay receipt](original-i16-luma.json)

The chroma replay uses arithmetic state checked at the end of luma. It matched all 888 signed chroma levels and 7,684 consumed bits across 1,430 chroma DC and AC blocks. Its inverse transform used each plane's original PPS weights and QP derivation, and matched all 18,304 pre-deblocking Cb and Cr pixels against stock FFmpeg at native PTS with both stall patterns. [Chroma replay receipt](original-i16-chroma.json)

The continuous macroblock replay starts from the checked post-QP state once per original slice start and reuses the same CABAC context bank and bit stream through all three residual stages. Both stall patterns matched 3,861 residual blocks, 59,668 original source bits, and 54,912 decoded Y, Cb, and Cr pixels across 143 complete macroblocks. It samples pre-deblocking pixels from stock FFmpeg by native PTS. [Continuous macroblock receipt](original-i16-macroblock.json)

The continuous Intra8 replay uses `original-i-slices.txt` and `original-i-residual-seams.json` from the same checked I-syntax run. Use the unpacked FFmpeg 8.0 source as `FFMPEG_SOURCE_DIR` for the independent progressive CABAC tables. The RTL carries its arithmetic state through all four luma blocks, both chroma planes, and the first macroblock's source terminate bin. The complete UHD first I picture and the eight asserted terminate bins also have an independent software reference. [Intra8 macroblock receipt](original-i8-macroblock.json) · [First I-picture reference](../reference/README.md)

Both map blocks and both level configurations passed Quartus analysis and elaboration on the HawkEye Arria 10 target with zero errors and warnings. [Elaboration receipt](elaboration.json)

## Original inter 4×4 luma residual

The progressive category-2 worker decodes all 16 luma blocks in native block order, including each transform's coefficient zero. It accepts effective left and top coded flags from the current slice and translates the shared CABAC residual requests to category-2 contexts. The pixel worker inverse-scales the signed raster levels with the active inter PPS weights, adds the four-by-four motion predictor and clips to eight bits.

The replay seeds the unchanged CABAC arithmetic from the stock post-QP boundary of Sony AU3 MB8674. It consumes 143 original bits and matches all 16 coded-block decisions and context states, 26 signed levels, and 256 reconstructed luma samples under both stall schedules. The final bit cursor, range, and offset are `(33589, 320, 212)`. The original bits, context seed, predictor and stock pixels stay in private scratch. [Native 4×4 luma receipt](sony-inter-luma4-mb8674.json)

Use the private FFmpeg source prepared by `probe_p_picture.py` in the [native P restart replay](../syntax/inter_first/p_slice_restart/README.md). That oracle logs the original coefficients, predictors and reconstructed samples for Sony AU3 through row 36. Copy that source tree to `ORACLE_COPY` so the earlier oracle stays available. Use the original four-access-unit `NATIVE_PREFIX` and fresh paths for the generated source, trace and replay output.

```sh
python3 "$residual/instrument_inter_luma4.py" "$ORACLE_COPY/libavcodec/h264_cabac.c" "$TRACE_SOURCE"
cp "$TRACE_SOURCE" "$ORACLE_COPY/libavcodec/h264_cabac.c"
make -j1 -C "$ORACLE_COPY"
"$ORACLE_COPY/ffmpeg" -hide_banner -nostdin -v repeat+info -xerror -threads 1 -f h264 \
  -i "$NATIVE_PREFIX" -map 0:v:0 -f null - 2> "$STOCK_TRACE"
python3 "$residual/test_inter_luma4_native.py" "$NATIVE_PREFIX" "$STOCK_TRACE" "$REPLAY" \
  --verilator "$VERILATOR"
```
