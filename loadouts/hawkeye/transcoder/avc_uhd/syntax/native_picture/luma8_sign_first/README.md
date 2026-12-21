# Sony LUMA8 SIGN-to-FIRST turnover

The LUMA8 residual worker counts nonzero coefficients while building its 64-position map. The level decoder prepares the following FIRST and unary contexts for both possible current magnitude classes. A retiring SIGN can issue the next FIRST when the map still has a coefficient credit and arithmetic accepts the command. A stalled FIRST remains registered for retry. The existing context bridge still chooses the newest matching context for the command. The overlay preserves reverse scan placement, both saturated context counts, the bypass escape, the held block result and the error boundary. The source stager checks the controls against the sealed paired deck. [Paired native control](../header_lookahead/sony-au0-header-lookahead-i16-pair-vcl4.json)

The directed test compares the original worker and the overlay to the FFmpeg CABAC reference under ready and stalled schedules. Each schedule covers 323 macroblocks, 431 blocks, 255,574 bins, 286 injected faults and 10,941 legal SIGN continuations. The tests include full 64-mark blocks, repeated contexts, escape tails, oversized positive coefficients and the signed 16-bit negative limit. LUMA8 offers all 10,941 continuations on the ready schedule. The stalled schedule accepts 7,365 immediately and carries 3,576 in its retry register. [Directed RTL receipt](sony-au0-luma8-sign-first-directed.json)

## Original Sony AU0 VCL4

| Exact native replay | Slice clocks | Saved from paired control | Slice rate at assumed 125 MHz |
| --- | ---: | ---: | ---: |
| Paired control | 4,632,969 | 0 | 26.981/s |
| CBF only | 4,573,481 | 59,488 | 27.331/s |
| LUMA8 only | 4,363,273 | 269,696 | 28.648/s |
| CBF and LUMA8 | 4,303,785 | 329,184 | 29.044/s |

The two LUMA8 replays each matched all 4,080 macroblocks and 1,566,720 stock I420 bytes. They matched 269,904 independent LUMA8 decision records, including context index, decoded bin, adapted state, range, offset and bit cursor. The original source has 92,867 FIRST decisions. It starts 3,588 coefficient blocks and continues within blocks 89,279 times. All 89,279 continuations were accepted. There were 89,275 direct arithmetic commands with authoritative context checks, including 40,019 same-index forwards. The original positive termination, 88,723 I16 pairs and 40,800 chroma block retirements were exact. [CBF only](../cbf_hot/sony-au0-cbf-hot-vcl4.json) · [LUMA8 only](sony-au0-luma8-sign-first-vcl4.json) · [Combined](sony-au0-luma8-sign-first-cbf-vcl4.json)

The LUMA8 stage removes 89,279 LEVEL_START clocks and 92,867 coefficient-result clocks. A total of 1,373 clocks return as block-output waits, leaving 180,773 fewer LUMA8 worker-no-offer clocks. The bridge also eliminates 89,279 clocks without a same-edge replacement and gains 356 late-response clocks. These disjoint bridge totals account for all 269,696 saved clocks. In the combined run CBF removes a further 92,666 registered lookup clocks while adding 29,058 worker-no-offer clocks and 4,120 clocks outside the residual phase. The combined slice remains 397,535 clocks above the 32 Hz slot at 125 MHz. This is one original slice in RTL simulation. Fitted timing and full-picture throughput remain open.

## Reproduction

Supply fresh output directories and the sealed post-I16 paired source roots. `--action stage` checks the input hashes and writes the source manifest. `--action lint` adds Verilator elaboration. The replay builds with one worker and compares the original source and output. Use `--reuse-linked` with a previous output directory to compare a fresh replay against its exact compiled HDL manifest without building again.

```sh
nice -n 17 python3 -B test_luma8_sign_first.py \
  "$NATIVE_AU0_ORACLE/src" "$LUMA8_DIRECTED" --verilator "$VERILATOR"

nice -n 17 python3 -B replay_luma8_sign_first.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$LUMA8_JOINED" \
  --sources "$NATIVE_PAIR_STAGE" "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}" \
  --action replay --verilator "$VERILATOR"

nice -n 17 python3 -B replay_luma8_sign_first.py \
  "$NATIVE_AU0_ORACLE" "$NATIVE_AU0_WORK" "$LUMA8_CBF_JOINED" \
  --sources "$NATIVE_PAIR_STAGE" "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}" \
  --action replay --verilator "$VERILATOR" --with-cbf
```
