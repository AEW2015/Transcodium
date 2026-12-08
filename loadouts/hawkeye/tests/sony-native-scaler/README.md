# Sony native RTL downscale and encode

Decode the unchanged first Sony P picture with the [same-instance native AVC test](../../transcoder/avc_uhd/syntax/inter_first/p_same_instance_picture/README.md). The replay below consumes the I420 bytes that test assembled from accepted decoder RTL outputs. The decoder uses the pinned original AU0 reference surface in its test harness. The native packet is decode index 3 and presentation index 5, with PTS 5005 and DTS 2002 at a time base of 1/30000.

The [same-instance B replay](../../transcoder/avc_uhd/syntax/inter_first/b_same_instance_picture/README.md) also reconstructs native AU1, which is the first displayed picture. Its original presentation index, PTS and DTS are all zero. Both paths preserve the original duration of 1001 ticks at a time base of 1/30000. The presentation receipt binds the actual raster, original slice ordering and source timestamps. [Native picture order](../../transcoder/avc_uhd/syntax/inter_first/b_same_instance_picture/sony-initial-presentation-with-b.json)

The 16-byte packed box scaler checks all 3,110,400 accepted 1080p samples against the integer 2×2 reference. The same RTL output feeds the q118 AV1 stripe encoder and the four-byte HEVC I_PCM encoder. Dav1d and libaom decode identical AV1 pixels. FFmpeg and libde265 decode identical HEVC pixels, and the FFmpeg NV12 output is byte-identical to the RTL scaler output. The AV1 packet is 69,742 bytes and measured 90.410 VMAF for this picture. The AU1 B replay matched both AV1 decoders and scored 90.363 for the picture. Its HEVC output preserved every scaler sample. [AU3 replay](sony-au3-1080p-av1-hevc.json) [AU1 replay](sony-au1-1080p-av1-hevc.json)

Use the prepared P4 `4b874c0e` model directory from the [HEVC recipe](../prores-lt-functional/p4-address/README.md#write-verification-and-completion-capture). It contains the encoder sources and the generated 1080p headers. Run with the VMAF-enabled FFmpeg build, its libdav1d and libaom decoders, and the independent `dec265` executable.

```sh
python3 loadouts/hawkeye/tests/sony-native-scaler/replay.py \
  "$DECODER_WORK/sony-au3-gap-0.i420" \
  "$DECODER_WORK/sony-p-same-instance-gap-0.json" \
  "$P4_CANDIDATE/model-project" "$FRESH_OUTPUT" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265" \
  --presentation "$SONY_ORDER_RECEIPT"
```

For the first displayed B picture, use its captured `sony-au1-gap-0.i420`, the `sony-b-same-instance.json` decoder receipt, and `--access-unit 1`.

The decoder, scaler, and encoders run as separate RTL simulations. Each one-picture replay leaves joined display-order transport, sustained source cadence, held-out quality, timing and physical qualification open.

## Three consecutive Sony pictures in display order

Use the result directory from the RTL presentation scaler. The runner checks the original AU1, AU2 and AU0 timeline and the three exact 1920×1080 raster hashes. It interleaves the existing Cb and Cr bytes for the encoder interface. [Presentation scaler](../../transcoder/avc_uhd/surface/README.md)

```sh
python3 loadouts/hawkeye/tests/sony-native-scaler/replay_display_encoders.py \
  "$PRESENTATION_REPLAY" "$P4_HEVC_DECK" "$FRESH_OUTPUT" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The two AV1 decoders agreed on all three q118 outputs. The clip scored 93.895 mean and 90.818 interpolated p05 VMAF over 0.1001 seconds. The two HEVC decoders each matched all 9,331,200 scaler samples. These are separate encoder simulations fed by the exact RTL presentation capture. [Three-picture receipt](sony-au1-au2-au0-1080p-av1-hevc.json)
