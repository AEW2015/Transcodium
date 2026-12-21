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

The separate upload-width candidate reuses the source-verified P4 H2C DMA engine. It issues reads up to 256 bytes and models host completions split at 128-byte boundaries. Its six exact outputs reached 31.924 modeled fps. The first upload fence moved from 9.126 ms to 6.049 ms after simulation start. Worst release-to-host latency fell from 68.472 ms to 65.395 ms, with six 50 ms deadline misses. A physical run will require a negotiated maximum read request size of at least 256 bytes. [Upload-width receipt](../../../../tests/prores-lt-functional/p1-upload-256-replay.json)

Set `P4_DONOR_FIT` to the combined P4 `6994b4ae` fit deck and use a fresh output directory. The tool verifies the model and fit sources before applying the H2C change.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/compare_p1_upload_width.py \
  "$P1_STRIPE" "$P4_DONOR_FIT" "$PACKETS" "$CAMERA_OBU" "$P1_WIDE_REPLAY" \
  --verilator "$VERILATOR" --ffmpeg "$FFMPEG"
```

Add `--independent-intra` to this command with a fresh output directory to test earlier admission for independent pictures. The gate retains the random-access and keyframe checks. The six exact outputs reached 31.949 modeled fps and 51.750 ms worst latency. All six still exceeded 50 ms. [Independent intra replay](../../../../tests/prores-lt-functional/p1-independent-intra-replay.json)

## Progressive scaler stripes

With `--independent-intra --profile-surface-fences`, the replay observes every scaler write response and checks that each source surface retires 97,200 unique 32-byte lines. The first stripe's 5,760 lines retire 16.526–16.999 ms before the corresponding full surface in the six originals. [Control write-fence measurements](../../../../tests/prores-lt-functional/p1-surface-fences-replay.json)

Add `--progressive-scaler` to the same settings with a fresh output directory. The encoder starts as soon as the first write-fenced stripe is available, and each later fill waits for its own luma and UV lines. Slot and lease stay in the existing codec domain. Output stays gated until the provisional surface is formally published after successful ProRes decode. The integrated model delivered six exact original-camera outputs at **31.900 fps**, with **35.049 ms** worst release-to-host and zero 50 ms deadline misses. Both AV1 decoders matched the original q120 oracle. The result is a six-picture native model. The production candidate still needs Arria 10 timing, paced board measurements and held-out quality qualification. [Progressive replay](../../../../tests/prores-lt-functional/p1-progressive-scaler-replay.json)

The standalone Verilator fence checks additionally cover full write-credit turnover, all 17 stripes in independent order, an error response, an unsolicited response, an out-of-surface write, abort and a clean restart. Compile `prores_nv12_stripe_fences.sv` and `prores_nv12_stripe_fences_tb.sv` with `--binary --timing --assert -Wno-fatal -j 1 --top-module prores_nv12_stripe_fences_tb` and run the generated `Vprores_nv12_stripe_fences_tb`.

Use `--independent-intra --progressive-scaler --provisional-fault` with a fresh replay directory for the integrated rejection test. The testbench injects a failed AXI write response after the first scaler stripe read. The scaler reports `0xf2`, the matching Linux-visible completion reports `0xb2`, and the model publishes zero bytes before entering recovery. [Fault replay](../../../../tests/prores-lt-functional/p1-progressive-scaler-fault.json)
