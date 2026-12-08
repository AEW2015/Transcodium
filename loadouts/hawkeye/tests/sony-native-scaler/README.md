# Sony AU3 native RTL downscale and encode

Decode the unchanged first Sony P picture with the [same-instance native AVC test](../../transcoder/avc_uhd/syntax/inter_first/p_same_instance_picture/README.md). The replay below consumes the I420 bytes that test assembled from accepted decoder RTL outputs. The decoder uses the pinned original AU0 reference surface in its test harness. The native packet is decode index 3 and presentation index 5, with PTS 5005 and DTS 2002 at a time base of 1/30000.

The 16-byte packed box scaler checks all 3,110,400 accepted 1080p samples against the integer 2×2 reference. The same RTL output feeds the q118 AV1 stripe encoder and the four-byte HEVC I_PCM encoder. Dav1d and libaom decode identical AV1 pixels. FFmpeg and libde265 decode identical HEVC pixels, and the FFmpeg NV12 output is byte-identical to the RTL scaler output. The AV1 packet is 69,742 bytes and measured 90.410 VMAF for this picture. [Staged replay receipt](sony-au3-1080p-av1-hevc.json)

Use the prepared P4 `4b874c0e` model directory from the [HEVC recipe](../prores-lt-functional/p4-address/README.md#write-verification-and-completion-capture). It contains the encoder sources and the generated 1080p headers. Run with the VMAF-enabled FFmpeg build, its libdav1d and libaom decoders, and the independent `dec265` executable.

```sh
python3 loadouts/hawkeye/tests/sony-native-scaler/replay.py \
  "$DECODER_WORK/sony-au3-gap-0.i420" \
  "$DECODER_WORK/sony-p-same-instance-gap-0.json" \
  "$P4_CANDIDATE/model-project" "$FRESH_OUTPUT" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The decoder, scaler, and encoders run as separate RTL simulations. This one-picture replay leaves joined display-order transport, sustained source cadence, held-out quality, timing and physical qualification open.
