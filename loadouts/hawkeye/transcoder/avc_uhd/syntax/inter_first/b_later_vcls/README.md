# Sony B AU1 remaining original VCLs

The replay processes the original fourth through eighth Sony A7C B VCLs with the SystemVerilog sources from the complete third VCL. Each replay starts at the VCL's original `first_mb_in_slice`, loads the original CABAC payload, and runs through its positive terminate bin. The source reports cover 20,400 macroblocks and 462 inter macroblocks with coded 4×4 luma. The standalone RTL model uses zero- and three-cycle stall schedules for every slice. It checks reference fetch coordinates, native entropy state, residual slots and per-sample Y/Cb/Cr prediction and reconstruction against the source oracle and stock FFmpeg decode. [Complete third VCL](../b_full_third_vcl/README.md) · [Later VCL source index](sony-b-later-source.json)

| VCL | First macroblock | Last macroblock | 4×4 luma macroblocks |
| --- | ---: | ---: | ---: |
| 4 | 12000 | 16079 | 207 |
| 5 | 16080 | 20159 | 174 |
| 6 | 20160 | 24239 | 39 |
| 7 | 24240 | 28319 | 28 |
| 8 | 28320 | 32399 | 14 |

All eight native VCLs have one active L1 reference and use unweighted prediction. The aggregate joins the first two VCLs, exercised consecutively on one RTL instance, with six complete standalone VCL runs. This evidence covers Sony AU1 simulation with its pinned AU0 L1 surface. Hardware timing, picture-buffer integration and full stream acceptance are separate milestones.

## Reproduce

Prepare the private Sony fixture, stock `ffmpeg` and prerequisite work directories using the [third VCL reproduction](../b_full_third_vcl/README.md). Use fresh directories for `LATER_ORACLE` and `LATER_WORK`. The source build reuses the earlier FFmpeg checkout and the replay runs Verilator with one build worker.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_later_vcls
python3 "$base/probe_b_later_vcls.py" "$LATER_ORACLE" "$THIRD_ORACLE" \
  "$FIXTURE" "$PREFIX" --ffmpeg "$FFMPEG"
python3 "$base/test_sony_b_later_vcls.py" "$LATER_WORK" "$FIXTURE" "$HEADERS" \
  "$PREFIX" "$REFERENCE" "$LATER_ORACLE" "$THIRD_WORK" "$GRID_WORK" \
  "$RASTER_WORK" "$DISPATCH_WORK" "$INTRA_WORK" "$SPAN_WORK" "$LUMA4_WORK" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
python3 "$base/verify_sony_b_picture.py" --later-directory "$LATER_WORK" \
  --output "$LATER_WORK/sony-b-eight-vcl-aggregate.json"
```

`--slice` selects an individual VCL for reproduction and can be repeated. The committed source index and receipts record hashes. Camera data, decoded frames, stimulus bytes and raw comparison logs stay in the private work directories.

## Initial picture order

The first six packets decode in order `0, 1, 2, 3, 4, 5` and display in order `1, 2, 0, 4, 5, 3`. The verifier checks type-0 picture order count, signed packet timestamps, the AU0 reference hash and the completed AU3 RTL raster. [Initial presentation receipt](../b_same_instance_picture/sony-initial-presentation.json)

```sh
order=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_same_instance_picture
python3 "$order/verify_sony_initial_presentation.py" "$FIXTURE/packet_manifest.json" \
  "$HEADERS" "$REFERENCE" "$P_PICTURE/sony-au3-gap-0.i420" --output "$PRESENTATION_RESULT"
```
