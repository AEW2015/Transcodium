# Original Sony AU2 B picture

AU2 is the second picture in presentation order. Its access unit uses the same pin-verified AU0 I420 reference surface as AU1. The source audit matches all 32,400 macroblocks against stock FFmpeg, records each untouched CABAC payload hash and positive terminator, and identifies the six I_8×8 transitions. All 30 inter 8×8 grids use the existing L1 subpartition path. [Complete AU2 source audit](sony-b-au2-picture-source.json)

| Original VCL | Macroblocks | CABAC bytes | Inter 4×4 luma macroblocks | I_8×8 macroblocks |
| ---: | --- | ---: | ---: | --- |
| 1 | 0–3839 | 9,581 | 0 | 291, 531, 1967 |
| 2 | 3840–7919 | 8,436 | 0 | 4383 |
| 3 | 7920–11999 | 10,906 | 8 | |
| 4 | 12000–16079 | 13,312 | 177 | 13459 |
| 5 | 16080–20159 | 12,125 | 182 | 16321 |
| 6 | 20160–24239 | 7,107 | 38 | |
| 7 | 24240–28319 | 8,105 | 11 | |
| 8 | 28320–32399 | 6,839 | 0 | |

The later I_8×8 macroblocks at MB4383, MB13459 and MB16321 use chroma plane mode 3. The test driver preserves one RTL instance across selected VCLs, proves each native CABAC start and drain, and records separate receipts. In a whole-picture run it assembles the raster from accepted inter and intra handshakes and checks for duplicate or missing samples before comparing all 12,441,600 bytes to FFmpeg.

The zero-gap RTL run passed all eight native VCLs. It matched the full 3840×2160 I420 raster, checked all 416 coded inter 4×4 blocks and 10,816 residual slots, and captured every luma and chroma byte at its original picture coordinate. AU1, AU2 and AU0 now occupy the first three contiguous presentation indices with original PTS values 0, 1001 and 2002 at a time base of 1/30000. [Whole-picture RTL receipt](sony-b-au2-picture-rtl.json) · [First three presentation surfaces](sony-first-three-presentation-surfaces.json)

## Reproduce

Generate `AU2_VCL1_ORACLE` and `AU2_VCL1_WORK` from the [sealed first VCL](../b_au2_first_vcl/README.md). Use fresh `AU2_PICTURE_ORACLE` and `AU2_PICTURE_WORK` directories. Source instrumentation and model compilation each use one worker. Each requested stall schedule runs serially.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_au2_picture
python3 "$base/probe_sony_b_au2_picture.py" "$AU2_PICTURE_ORACLE" "$AU2_VCL1_ORACLE" \
  "$FIXTURE" "$HEADERS" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_au2_picture.py" "$AU2_PICTURE_WORK" "$AU2_PICTURE_ORACLE" \
  "$FIXTURE" "$HEADERS" "$PREFIX" "$REFERENCE" "$AU2_VCL1_WORK" "$REENTRY_WORK" \
  "$PREFIX_WORK" "$THIRD_WORK" "$GRID_WORK" "$RASTER_WORK" "$DISPATCH_WORK" \
  "$INTRA_WORK" "$SPAN_WORK" "$LUMA4_WORK" --gap 0 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

`--first-slice` and `--last-slice` select a contiguous slice range. A complete run preserves actual output bytes as private `sony-au2-gap-GAP.i420`. Use `--gap 3` to exercise backpressure or request both gap settings by repeating the option.

Validate the initial presentation handoff with the captured AU1 and AU2 rasters and the stock-equal AU0 reference surface.

```bash
python3 "$base/verify_initial_surfaces.py" "$REFERENCE" "$AU1_RASTER" \
  "$AU2_PICTURE_WORK/sony-au2-gap-0.i420" \
  "$AU2_PICTURE_WORK/sony-b-au2-picture-rtl.json"
```
