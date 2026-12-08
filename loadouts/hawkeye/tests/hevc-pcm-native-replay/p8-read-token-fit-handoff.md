# P8 Bank A read-token fit handoff

The source-only P8 candidate `50a033e731519800c58299823a458828da836c6e53c84830400cfa4672dc6f95` changes the Bank A arbiter and its compiled base identity. It registers each owner's expected `RLAST` before return routing. The generated model retained the new per-owner register. Both the 3-credit and 16-credit directed tests matched the old arbiter on every cycle, including same-edge replacement, full queues, stalled returns for either owner, and concurrent valid B retirement during a malformed R. [Directed receipt](p8-read-token-directed.json)

The joined RTL replay returned all 24 frozen AVC access units at 32.067495 modeled fps. The maximum release to acknowledgment was 45.158048 ms, the backlog peaked at two, and every picture met the 50 ms deadline. All 240 event timestamps matched the prior `verify-response` run. FFmpeg and the rebuilt JM 19.0 decoder both matched the original 74,649,600 visible I420 bytes. The JM build used the archived `fab245b35f55bdea1ccace6cb334642015b7fffc` source, and the receipt records the new executable hash and the matching config hash. [Joined receipt](p8-read-token-joined.json)

```sh
tests=loadouts/hawkeye/tests/hevc-pcm-native-replay
python3 -B loadouts/hawkeye/quartus/prepare.py "$HAWKEYE_ASSETS" "$P8_CONTROL" \
  --profile hevc-avc-1080p-native-duplex-verify-response
python3 -B "$tests/join_p8_read_token.py" stage "$P8_CONTROL" "$P8_SOURCE_DECK"
python3 -B "$tests/join_p8_read_token.py" replay "$P8_CONTROL" "$P8_JOINED" \
  --oracles "$P8_PCM_ORACLES" --verilator "$VERILATOR" --ffmpeg "$FFMPEG" \
  --ldecod "$JM_DECODER" --control-transcript "$P8_CONTROL_TRANSCRIPT"
```

The standalone source and replay decks have identical prepared contents. For the container fit, relocate the verified external asset paths into the existing `/workspace` mount and hash the resulting QSF. Keep the prepared source identity with the fit. Inspect the original path from the token RAM through `base_read`, `read_owner` and grant admission into `read_remaining[1][2][5]`. Check the replacement expectation registers and the R return, AR admission and counter-update paths in all four corners. Reapply the global setup, hold, recovery, removal and pulse-width gates and the existing Bank A, codec and PCIe named audits to the assembled image.

The fitted parent still has separate Bank A RAM-to-pixel FIFO setup of −0.761 ns, expected-store-to-mismatch setup of −0.522 ns, and PCIe issue-to-H2C state setup of −0.359 ns. The new read-token model leaves these timing gates open. [Parent fit](../../../../benchmarks/hawkeye/hevc-avc-1080-native-verify-response-fit.json)

The P8 pixel follow-up places the existing 33-bit elastic buffer before the asynchronous FIFO in `prores_memory_pcm.sv`. The directed replay used both production FIFO connections at 200 MHz and 125 MHz. It matched 496 complete-frame tokens and 73 partial-frame tokens under stalls, filled the direct and buffered paths to 128 and 130 tokens, and verified reset discarded every pending token. The pixel source still needs the joined replay and fitted timing. [Pixel queue receipt](p8-pixel-queue-directed.json)

For the expected-store path, register individual masked byte mismatch flags at the existing Bank A comparison edge, then reduce them at the ordered response update. Verify the following reduction and the write fence with full write credits, adjacent returns, masked corruption, and B backpressure before fit.
