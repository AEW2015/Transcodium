# Live q120 camera packets on one Bank A lane

`av1_camera_bank_a_packet.sv` binds the surface and starts the packet on one handshake. Each tile supplies packed NV12 offsets to the verified Bank A line adapter. The adapter reads luma and UV from separate aligned bases over one 256-bit AXI lane. The wrapper accepts the packet engine's completion only when the last packet byte has transferred and the Bank A adapter's surface fence is ready. A new surface can bind after the external completion handshake.

The replay runs the six original Blackmagic P1 scaler frames through both live tiles. The memory model accepts one native read at a time. Read delays start at 38 cycles at 125 MHz, rounded from the 300 ns delay in the existing P3 Bank A model, with deterministic 0–4-cycle variation and a blocked AR grant every fifth cycle. The output also stalls periodically. The test checks every packet byte, aligned native reads, exact logical word retirement, and rejection of an early replacement surface. The low-latency diagnostic changes only the return-delay range to 4–7 cycles for the first camera frame.

All six packets matched 343,538 bytes, including the 57,692-byte maximum packet. Each frame retired 261,120 logical words per tile and 129,600 native reads before its surface fence. Actual return delays ranged from 38 to 42 cycles. Across the six pictures, the model counted 38,668 AR stall cycles and 57,259 packet-output stall cycles. The slowest frame took 6,897,865 cycles through surface retirement, or 18.12 fps at 125 MHz. Sequential native line service alone needed at least 5,443,198 cycles with the measured delays. [Bank A packet receipt](camera-bank-a-packet-result.json)

The low-latency diagnostic matched its entire 56,848-byte packet in 4,002,232 cycles, or 31.23 fps at 125 MHz. With the bounded 38–42-cycle profile, the two-outstanding issuer and UV strip improved the first frame to 5,676,856 cycles, or 22.02 fps. The sequential demand path still needs a source prefetch design for the 32 fps budget. [Tuned diagnostic](../bank_a_issue_packet/camera-bank-a-issue-packet-result.json) · [Stripe prefetch service plan](stripe-prefetch-plan.md)

The RTL and model run in one clock domain. The P1 Bank A memory clock crossing and board service timing remain integration work.

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/bank_a_packet/test_av1_camera_bank_a_packet.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$BANK_A_PACKET_RUN" \
  --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
