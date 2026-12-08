# Original Blackmagic ProRes LT to q120 AV1 in the native P1 model

The candidate derives from P1 base `05d227a7` and retains its PCIe, decoder, scaler, and DDR arbitration. It passes the leased scaler surface to the q120 stripe encoder over the existing dual-clock AXI bridge. The egress wrapper checks the assembler's frame length before offering the first packet byte. The two-byte temporal delimiter and 13-byte sequence OBU fit alongside a frame OBU of up to 65,521 bytes in the 65,536-byte slot. Successful results are all intra and report keyframe status on each completion.

The Verilator board-top replay submitted six distinct, original ProRes LT packets through modeled PCIe and DDR. The six output packets matched all 343,538 expected AV1 bytes and both stock decoders matched the expected 1080p I420 digest. The first-to-last completion interval was equivalent to **31.924 fps**. All six frames exceeded the **50 ms** release-to-host deadline, with a maximum of **68.472 ms**. The model establishes byte correctness and measures the integrated latency gap. The build still needs deadline fixes, routed timing and physical board validation. [Replay receipt](p1-stripe-native-replay.json)

Use the paired source-verified `fit-project` and `model-project` directories for `P1_CONTROL`. Set `PACKETS` to the original six `.prores` files from the camera replay oracle workflow. Set `CAMERA_OBU` to the checked q120 `camera-rtl.obu` stream used by the stripe packet replay. The stager records the active source list in each project and generates base `8ad1ec6d` with the default fitter-thread setting. [Original packets](../../../../tests/prores-lt-functional/README.md#native-board-top-model) · [q120 stripe packet replay](../stripe_packet/README.md)

```sh
stripe=loadouts/hawkeye/transcoder/av1/mode/p1_stripe
python3 "$stripe/stage_p1_stripe.py" "$P1_CONTROL" "$P1_STRIPE"
python3 "$stripe/replay_p1_stripe.py" "$P1_STRIPE" "$PACKETS" "$CAMERA_OBU" "$P1_REPLAY" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG" --jobs 1
```
