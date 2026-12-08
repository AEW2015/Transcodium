# Blackmagic AV1 keyframe prefix

`av1_camera_frame_prefix.sv` emits the byte-aligned AV1 uncompressed keyframe header and the one-byte tile-group header. Connect its byte stream and latched `prefix_bytes` count to [`av1_two_tile_obu.sv`](../entropy/av1_two_tile_obu.sv). The frame assembler supplies the OBU header, OBU length, and the first tile's two-byte little-endian size field. The prefix holds bytes and the last marker through backpressure and reports completion on a separate handshake.

The companion sequence header must describe Main profile, 8-bit 4:2:0 at 1920×1080, 64×64 superblocks, seven order-hint bits, selectable screen tools, and disabled superres, CDEF, restoration, film grain, frame IDs, and separate U/V quantizer deltas. The prefix encodes a shown keyframe, uniform 2×1 tiling, a single tile group and `TX_MODE_LARGEST`. It accepts per-frame base qindex, order hint, CDF controls, context-update tile ID, loop-filter levels, sharpness, delta enable, and reduced transform-set selection. Quantizer deltas, quantization matrices, segmentation, per-superblock delta Q and loop-filter delta updates are disabled. Base qindex zero returns an error because this prefix supplies lossy syntax. [AV1 bitstream syntax](https://aomediacodec.github.io/av1-spec/#uncompressed-header-syntax)

For the q120 pilot, the software comparison uses order hint zero, tile context ID zero, adaptive CDFs, zero loop-filter levels and sharpness, default loop-filter deltas with no updates, and the reduced transform set. Its prefix is eight bytes. The prior q112 Blackmagic range replay has active deblocking and uses ten-byte headers. The test gets the prefix boundary and configuration from FFmpeg `trace_headers`, then compares every emitted RTL byte with both sets of original software-encoded frame OBUs. It also covers 74 directed configurations, invalid declarations, reset, and stalls. [Frame-prefix receipt](camera-frame-prefix-result.json)

This check covers the frame and tile-group prefix. The sequence OBU and temporal delimiter come from the stream driver. Partition-tree, block-mode, intra and UV prediction mode, and transform-type entropy symbols still need to be generated alongside the verified hardware coefficient events before autonomous camera encoding.

```sh
python3 loadouts/hawkeye/transcoder/av1/prefix/test_av1_camera_frame_prefix.py \
  --camera-obu "$RANGE_REPLAY/rtl.obu" --scaler-i420 "$SCALER_I420" \
  --aomenc "$AOMENC" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```

`SCALER_I420` contains the first six visible 1920×1080 pictures from the Blackmagic P1 scaler RTL replay. The tool creates the q120 software comparison in private scratch and discards it after verification. [Original-camera scaler](../../../../../benchmarks/hawkeye/blackmagic-lt-1080-scaler-60-rtl.json)

Run `test_av1_camera_prefix_obu.py` with the same arguments to join the prefix generator and OBU assembler. The test fixture supplies traced configuration fields and the original software-generated tile payloads. The RTL generated each prefix, OBU size and tile length in the output. All 12 q112 and q120 camera frame OBUs matched byte-for-byte across 590,694 bytes with 196,798 output stall cycles. This verifies framing with supplied tile content. Partition and mode generation and a complete autonomous camera stream remain open. [Joined OBU receipt](camera-prefix-obu-result.json)

Quartus 26.3 passed standalone analysis and elaboration for `av1_camera_frame_prefix` on `10AX048E4F29E3SG` with zero errors and warnings. Add the SystemVerilog file to a project with that device and top-level entity, then run `quartus_syn av1_camera_frame_prefix --analysis_and_elaboration`. [Analysis and elaboration receipt](camera-frame-prefix-result.json)
