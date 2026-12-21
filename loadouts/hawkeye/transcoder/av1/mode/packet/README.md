# Fixed-profile AV1 camera packet prefix

`av1_camera_packet_prefix.sv` emits the two-byte temporal delimiter and the 13-byte sequence OBU before each checked 1080p qindex 120 key-frame OBU. The fixed sequence bytes reproduce the independently decoded camera profile. The start handshake precedes the first input byte. The stream can stall at any byte, and the packet end follows the accepted last frame byte. The wrapper forwards a single Frame OBU per start.

The directed replay passed all six packets and 343,538 bytes with 141,461 output-stall cycles. Both dav1d and libaom matched all 18,662,400 visible Y, Cb, and Cr samples. The harness supplies the verified Frame OBU bytes. Connecting this prefix to the live two-tile frame stage is a separate integration step. [Packet prefix receipt](camera-packet-prefix-result.json) · [Reference Frame OBU generation](../README.md)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/packet/test_av1_camera_packet_prefix.py \
  "$CAMERA_REPLAY/camera-rtl.obu" "$PACKET_RUN" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
