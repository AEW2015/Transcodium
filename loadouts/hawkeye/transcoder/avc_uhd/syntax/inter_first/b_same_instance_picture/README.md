# Sony B AU1 full raster in one RTL instance

The model accepts all eight original B VCLs in source order and retains one RTL instance through their accepted starts and positive terminators. Its I420 writer records accepted inter and I_8×8 chunks. The zero-gap run wrote every UHD raster address exactly once, matched all 12,441,600 bytes with the stock FFmpeg decode, and matched every VCL event and macroblock trace against the previously verified runs. The original AU0 L1 surface supplies inter reference samples. [Single-instance raster receipt](sony-b-same-instance.json) · [Two-schedule eight-VCL aggregate](../b_later_vcls/sony-b-eight-vcl-aggregate.json)

The initial presentation order is AU1, AU2, AU0, AU4, AU5, AU3. AU0 is an IDR I picture and is decoded before the earlier-presented AU1 B picture can use its samples. The signed PTS and DTS use the original time base of 1/30000. The timing audit preserves the manifest's separate 1001-tick offset for unsigned board timestamps. [Initial picture order and I/P rasters](sony-initial-presentation.json) · [Initial picture order with B raster](sony-initial-presentation-with-b.json)

## Reproduce

Prepare the private fixture and source-pinned work directories using the [later B VCL replay](../b_later_vcls/README.md) and its prerequisites. Use a fresh `B_PICTURE_WORK` directory. Omit `--gap` to run both stall schedules serially. Each requested schedule writes accepted Y, Cb and Cr bytes as `sony-au1-gap-GAP.i420` with dimensions 3840×2160.

```bash
base=loadouts/hawkeye/transcoder/avc_uhd/syntax/inter_first/b_same_instance_picture
python3 "$base/test_sony_b_same_instance.py" "$B_PICTURE_WORK" "$FIXTURE" \
  "$PREFIX" "$REFERENCE" "$FIRST_WORK" "$DISPATCH_WORK" "$THIRD_WORK" \
  "$LATER_WORK" "$GRID_WORK" "$RASTER_WORK" "$INTRA_WORK" "$SPAN_WORK" \
  "$LUMA4_WORK" --gap 0 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
python3 "$base/verify_sony_initial_presentation.py" "$FIXTURE/packet_manifest.json" \
  "$HEADERS" "$REFERENCE" "$P_RASTER" \
  --b-proof "$B_PICTURE_WORK/sony-b-same-instance.json" \
  --b-raster "$B_PICTURE_WORK/sony-au1-gap-0.i420" \
  --output "$B_PICTURE_WORK/sony-initial-presentation-with-b.json"
```
