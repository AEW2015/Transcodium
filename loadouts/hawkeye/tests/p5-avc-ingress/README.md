# P5 rejects the original Sony AVC access unit

This probe exercises the pinned P5 AVC input parser. Provide the original Sony A7C MP4 and the first supported AVC I_PCM packet from the previously checked 1080p P5 fixture. The script verifies both input hashes. It extracts one access unit with FFmpeg stream copy and uses stock FFmpeg H.264 decoding to make the accepted control's visible 8-bit I420 reference. The camera media, compressed access units and control reconstruction stay in the caller's scratch directory.

```sh
python3 loadouts/hawkeye/tests/p5-avc-ingress/probe.py \
    "$SONY_A7C_MP4" "$P5_FIXTURE/input-0.h264" "$SCRATCH/p5-avc-ingress"
```

Use `--ffmpeg` and `--verilator` to select specific executables. The parser and its header come from the two tracked recipes pinned by the script. Verilator uses this leaf directly with no board or vendor IP dependencies.

The Sony stream's first picture is a 3840×2160 High Level 5.1 IDR with eight slices and CABAC in the picture parameter sets. P5's exact accepted IDR prefix encodes the restricted 1080p Baseline I_PCM route. The earliest differing byte is zero-based index 10, where the Sony SPS NAL header is `0x27` and P5 expects `0x67`. The next byte signals High profile `0x64` on the Sony stream and Baseline `0x42` on the P5 control.

The RTL latched `0x20 UNSUPPORTED_HEADER` after 11 accepted bytes, drained all 2,227,959 bytes, and emitted zero provisional samples. The same rejection occurred before and after the valid control, whose 3,110,400 visible bytes matched the stock I420 byte for byte. The test holds terminal status under backpressure before admitting the next case. This is a parser-level result. [Recorded reproduction](result.json)

## Native UHD decoder fixture

Prepare the unchanged compressed input for a future UHD FPGA decoder using the exact Sony MP4. FFmpeg demuxes with stream copy, and the packager replaces AVCC lengths with Annex B start codes. It copies the original container SPS/PPS after the access-unit delimiter at each IDR. It reads the emitted file back and reconstructs every MP4 source packet byte for byte. All 435 access units and their original signed DTS and PTS values are recorded in `packet_manifest.json`. [Packaging evidence](../../../../benchmarks/hawkeye/sony-a7c-native-avc-packaging.json)

```sh
python3 loadouts/hawkeye/tests/p5-avc-ingress/prepare_native_avc.py \
    "$SONY_A7C_MP4" "$SCRATCH/sony-native-avc" --ffmpeg "$FFMPEG"
```

Submit `access_units.h264` in the listed decode order using its byte offsets and lengths. The first source DTS is −1001 ticks in the 1/30000 time base. For the unsigned board ABI, add the manifest's 1001-tick offset to **both** PTS and DTS and subtract it during muxing. The destination decoder must emit 3840 × 2160, 8-bit 4:2:0 surfaces in the recorded display order, with coded-frame identity available to recover presentation timestamps. The FPGA scaler then consumes those UHD surfaces directly. The offline software reference matched 435 decoded display hashes between MP4 and Annex B. The physical decoder and scaler qualification remain open.
