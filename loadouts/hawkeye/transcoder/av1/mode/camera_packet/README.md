# Complete live q120 camera packets

`av1_camera_buffered_packet.sv` starts the fixed-profile temporal delimiter and sequence header on the same accepted start as the live dual-tile Frame OBU engine. It holds the Frame OBU until the prefix serializer reaches the frame stream. The packet's final byte and the corresponding frame completion handshake preserve output backpressure.

The replay drives original Blackmagic P1 scaler NV12 pixels through the two addressed read interfaces. The RTL generates both tile payloads, the Frame OBU and the packet header. The test compares every accepted packet byte with the q120 camera stream that was decoded independently by libaom and dav1d. It keeps the memory latency and output stalls from the Frame OBU smoke.

All six original pictures produced 343,538 exact packet bytes. The assembled stream has the same SHA-256 as the stream decoded by both stock decoders. The largest packet was 57,692 bytes. The slowest frame took 3,701,161 cycles in the two-port model, including memory delays and output stalls. This projects 33.77 fps at 125 MHz and leaves 205,089 cycles within a 32 fps frame budget. [Complete-packet receipt](camera-buffered-packet-result.json)

For P1, offsets below 2,073,600 are relative to the leased luma base. The rest are relative to the leased UV base after subtracting that constant. A Bank A adapter must provide a 1920-byte pitch, combine the 64-bit requests into 256-bit reads, and preserve the reader lease and progress fence. The current test uses two independent model read ports. Board resource and timing closure and host-inclusive throughput remain part of P1 integration.

The native 65,536-byte packet slot must reserve 15 bytes for the temporal delimiter and sequence header. Thread the 65,521-byte Frame OBU limit into the frame assembler before its start handshake. The standalone Frame OBU module uses the assembler's default 65,536-byte limit, and this smoke compares packets already within the native slot budget.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/camera_packet/test_av1_camera_buffered_packet.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$PACKET_RUN" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
