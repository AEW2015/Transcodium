# Sony chroma first-level admission

The sealed Sony VCL4 chroma-chain replay reaches **4,170,041 clocks**. Saving 3,375 clocks would put the slice below the 30 Hz slot at an assumed 125 MHz. The original source contains 7,948 coded chroma DC blocks and 25,343 coded chroma AC blocks. Each currently spends one clock starting its first coefficient after the last map response. [Chroma control](../chroma_sign_first/sony-au0-chroma-sign-first-vcl4.json) · [Original source census](../chroma_sign_first/sony-au0-vcl4-chroma-continuations.json)

The overlay admits the idle coefficient worker on the accepted map response for signaled LAST or a valid inferred terminal position. The same edge records its coefficient mask and count. The first arithmetic command still issues after that edge using the existing DC/AC context translation. An errored map response leaves coefficient admission idle, and the existing registered LEVEL_START handles missing admission credit. Pixel, chroma-output and termination ownership stay with the proven deck. This creates a response-to-coefficient-start path and leaves the existing arithmetic feedback path in place. Fitted timing remains open.

The directed ready and stalled comparisons each saved exactly **399 clocks for 399 first coefficient starts**. They checked all 24,909 bin requests, 438 reconstructed blocks, 1,468 within-block SIGN continuations, and 53 injected arithmetic errors. The first request became visible one clock after the map response with the overlay, compared with two clocks for the control. [Directed RTL receipt](sony-au0-chroma-first-level-directed.json)

```sh
ionice -c3 nice -n 17 python3 -B test_chroma_first_level.py \
  "$NATIVE_CHROMA_STAGE/avc_cabac_chroma420_residual.sv" "$PINNED_I16_CHAIN" \
  "$FIRST_LEVEL_DIRECTED" --verilator "$VERILATOR"
ionice -c3 nice -n 17 python3 -B replay_chroma_first_level.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$FIRST_LEVEL_NATIVE" --action replay \
  --sources "$NATIVE_CHROMA_STAGE" "$NATIVE_CBF_LUMA8_STAGE" "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}" \
  --verilator "$VERILATOR"
```

The joined comparison requires the previous exact CBF observations and full LUMA8/chroma decision traces, the paired I16 commits, stock I420 bytes, and original terminal arithmetic. It measures the net cycle change against the sealed chroma deck without changing the feeding schedule.

The joined replay completed in **4,158,237 clocks**, saving **11,804**. It started all 7,948 DC and 25,343 AC first coefficients on the map edge, including 5,760 inferred terminal positions. Every original macroblock, both decision traces, all stock I420 bytes, the 40,800 chroma retirements and positive final termination matched. Missing first-level admission credit did not occur in this replay. [Joined native receipt](sony-au0-chroma-first-level-vcl4.json)

The cut removed **33,291 LEVEL_START clocks**. Chroma block-output waits grew by 20,211 clocks, while the I16 DC worker recovered 11 block-output waits, leaving 13,091 saved worker-no-offer clocks. Header waits grew by 1,287 clocks and all other bridge buckets remained exact. At 125 MHz this is **30.061 limiting slices per second**, with **8,429 clocks** of margin against the 30 Hz slot and **251,987 clocks** still needed for the 32 Hz slot. The measured cycle count would need about 124.747 MHz to reach 30 limiting slices per second. This result covers the original VCL4 RTL model under its sealed stalls. Fitted timing, full-picture cadence and hardware performance remain open.

## Original eight-slice service

The slice schedule reuses the verified 68-source executable, with one model process per original compressed RBSP. The three-cycle feeder, block-output and pixel-ready schedule is identical for each slice. Each process checks the original arithmetic boundary at every macroblock, the logical CABAC commands, positive termination, and every stock I420 byte in its strip.

| Original slice | Macroblocks | Clocks through last pixel | Slices/s at assumed 125 MHz |
| --- | ---: | ---: | ---: |
| VCL1 | 3,840 | 3,849,545 | 32.471 |
| VCL2 | 4,080 | 4,069,881 | 30.713 |
| VCL3 | 4,080 | 4,105,241 | 30.449 |
| VCL4 | 4,080 | 4,158,237 | 30.061 |
| VCL5 | 4,080 | 4,142,481 | 30.175 |
| VCL6 | 4,080 | 4,044,633 | 30.905 |
| VCL7 | 4,080 | 3,999,021 | 31.258 |
| VCL8 | 4,080 | 3,961,081 | 31.557 |

The eight strips cover all 32,400 macroblocks. Host assembly reproduces the exact independent UHD I420 SHA-256 `6bd7694e672cec439ad4c80304536be7814c02dd959cd7dc4146b9592ec7a25b`. VCL4 is the slowest independently serviced slice. A parallel picture at 30 Hz would also need to meet shared input, bank, and DDR publication service within the same slot. The sum of 32,330,120 isolated service clocks does not include the live transport or shared fence. [Original eight-slice capacity receipt](sony-au0-first-level-slice-service.json)

```sh
ionice -c3 nice -n 17 python3 -B replay_au0_slice_schedule.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$FIRST_LEVEL_NATIVE" "$SLICE_SERVICE_PROOF"
```

## Live Annex B and shared DDR staging

`stage_first_level_live_annexb.py` keeps the older exact Annex B framer, live PPS wrapper, I420 writer and shared picture fence source. The retimed row wrapper takes the existing forwarded `slice_data_error` into its CABAC feeder. The old C++ check now accepts up to nine consumed bits per window clock and still checks every macroblock's exact source bit count, arithmetic state and termination. The existing serial writer assigns each slice's raster range in order and publishes only after all accepted DDR responses retire. The composition keeps the original eight row-aligned Sony IDR slices and the supported PPS path. [Older live Annex B and DDR proof](../../../surface/au0_serial_picture/sony-au0-serial-picture-live.json)

The latest composition passed strict Verilator lint across 79 files. The stage pins the original Annex B bytes, all eight de-escaped RBSPs and the stock picture, then records the source hashes and emits the compile input list. [Latest live staging receipt](sony-au0-first-level-live-annexb-stage.json)

One RTL decoder accepted all eight original slices without a reset between slices and consumed the full 2,227,972-byte Annex B AU0. The shared round-robin DDR interface locked each AW/W pair to its raster writer and matched all 388,800 tagged B responses, with a peak of eight pending. The picture fence published once at **31,878,988 clocks**, after the last decoder completion at 31,864,487 and final B at 31,878,985. The actual accepted DDR writes reproduced the full 12,441,600-byte stock I420 image. The same ready input and modeled DDR-stall settings previously took 97,852,615 clocks. This is serial first-picture service of **3.921 pictures per second** at an assumed 125 MHz. Parallel decoder traffic, continuous clip playback, fitted timing, and hardware remain open. [Live serial Annex B and DDR receipt](sony-au0-first-level-live-annexb.json)

```sh
nice -n 17 python3 -B stage_first_level_live_annexb.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$FIRST_LEVEL_NATIVE" "$LATEST_LIVE_STAGE" \
  --action lint --verilator "$VERILATOR"
ionice -c3 nice -n 17 python3 -B replay_first_level_live_annexb.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$LATEST_LIVE_STAGE" "$LATEST_LIVE_PROOF" \
  --gap 0 --verilator "$VERILATOR"
```
