# Two-outstanding camera packet diagnostic

This replay reuses the sealed same-clock packet and surface-fence RTL. The Bank A stager substitutes the two-entry ordered native read issuer. Pass `--uv-strip` to retain the 16 UV lines for the current chroma block per tile, allowing Cr to reuse the lines fetched by Cb. The testbench stages the exact single-lane checker and adds an in-order queue of two native responses. The logical tile request and surface-fence checks remain the same.

The diagnostic uses one 256-bit return channel and the same 38–42-cycle return-delay profile as the single-outstanding replay. The queue can overlap the two tile reads and still returns responses in address-acceptance order. The test records how often two requests are outstanding, the actual return latency, and every complete packet byte.

The UV-strip run matched all 56,848 packet bytes from the first Blackmagic frame. It read 97,200 native lines, down from 129,600 in the single-outstanding adapter, and had two native reads pending for 713,083 cycles. It returned data in 38–42 cycles after each accepted AR and retired the exact packet and its source in 5,676,856 cycles. That is 22.02 modeled fps at 125 MHz, leaving a 1,770,606-cycle deficit at 32 fps. [Tuned packet receipt](camera-bank-a-issue-packet-result.json) · [Stripe prefetch plan](../bank_a_packet/stripe-prefetch-plan.md)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/bank_a_issue_packet/test_av1_camera_bank_a_issue_packet.py \
  "$SCALER_NV12" "$CAMERA_REPLAY_DIRECTORY" "$ISSUE_PACKET_RUN" \
  --uv-strip --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
```
