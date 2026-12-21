# Dual-tile q120 camera Frame OBU

`av1_camera_buffered_frame.sv` starts two live shared-chroma tiles on one frame. Each tile generates its own predictor borders and fetches source samples through `av1_camera_nv12_source.sv`. The source accepts relative byte addresses for tightly packed 1920×1080 NV12. It reads aligned 64-bit words, sends two four-pixel groups per luma word, and deinterleaves one four-pixel group per chroma request. It clamps each padded bottom read to the last visible source row.

Each tile has its own read request and response ports with one outstanding transaction. Request addresses are relative to the active frame surface. The source counts accepted groups per plane and stops at that plane's block size before waiting for the next leaf. A caller exposes the same NV12 surface on both ports until the frame drain completes. Both tiles hold their finalized byte streams and lengths while the fixed-profile prefix generator and OBU assembler serialize the frame in tile order. Temporal-delimiter and sequence-header output and the native P1 DMA integration are outside this wrapper.

The smoke test reads the original P1 Blackmagic frames through a stalled memory model and compares every emitted Frame OBU byte against the independently decoded q120 reference. It checks request alignment, response retirement, packet backpressure and tile concurrency.

The first original camera frame produced all 56,833 Frame OBU bytes exactly. It completed in 3,663,192 simulated cycles under bounded stalls, a projection of 34.12 fps at 125 MHz with the tested two-port memory model. The two ports read 261,120 words each, totaling 4,177,920 bytes. An adapter for native P1 needs to map the luma and chroma offsets to their leased surfaces, coalesce the 64-bit requests into Bank A transactions and preserve the lease until both readers and the memory fence retire. [Frame smoke receipt](camera-buffered-frame-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/frame/test_av1_camera_buffered_frame.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$FRAME_RUN" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
