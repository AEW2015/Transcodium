# Automatic source stripes for live camera packets

`av1_camera_stripe_packet.sv` connects the complete q120 packet pipeline to the two-bank stripe buffer. It captures the source slot, lease and separate luma and UV bases at frame start. The first fill fetches 64 Y rows and 32 UV rows. The next stripe fills the other bank while both tiles use the active stripe. The controller switches only after both tiles present requests for the next stripe and all active-bank word responses have retired. The short last stripe fetches the remaining 56 Y rows and 28 UV rows. The final tagged release follows the accepted final packet byte and both logical source streams.

Six consecutive pictures from the original Blackmagic FPGA-scaled NV12 surface reproduced all 343,538 q120 packet bytes, with a largest packet of 57,692 bytes. The model read 97,200 unique native lines per frame, activated all 17 stripes per frame, and incurred 15,879–15,881 cycles of startup wait. Later stripe activations had zero fill-wait cycles in all six frames. The worst accepted frame start to tagged source fence took 3,495,431 cycles, which models 35.76 fps at 125 MHz and leaves 410,819 cycles of margin at 32 fps. These measurements use distinct luma and UV bases, a single 256-bit response lane, up to 16 ordered outstanding reads, 38–42-cycle programmed returns and 57,259 total output stall cycles. [Six-frame simulation receipt](camera-stripe-packet-result.json)

The adapter runs in the codec clock domain for this replay. The native P1 integration needs the Bank A clock crossing, requester arbitration, packet-slot cap and fitted resource and timing checks. [Directed stripe buffer](../stripe_prefetch/README.md)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/stripe_packet/test_av1_camera_stripe_packet.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$STRIPE_PACKET_RUN" \
  --frames 6 --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
