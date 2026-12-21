# P1 native stripe read clock crossing

The exact P1 manifest sources for `surface_axi_clock_bridge` and `native_stream_async_fifo` carry the stripe reader's ordered single-beat AR and R channels between the 125 MHz codec clock and the 200 MHz Bank A clock. The existing bridge has four AR entries and eight R entries. Its read address channel carries address and length. P1's memory-side Bank A arbiter assigns requester ID 2 to those addresses and routes ID 2 responses back across the bridge. The return channel preserves RID, RRESP, RLAST and all 256 data bits. [P1 source manifest](../../../../quartus/prores-av1-1080p-native-duplex/manifest.json)

The directed test checked 5,760 exact native lines for a full stripe and 5,040 for the final partial stripe, with independent clocks, 38–42 Bank A cycles of modeled memory latency and injected backpressure on each side. Peak outstanding was 16 at the codec and 14 at the Bank A port. A fault job checked its first eight valid lines, drained all 20 native reads and retained the failed command's tag until acknowledgement. A final valid command verified reuse after drain. This replay measures the bridge and stripe reader seam. The six-frame throughput comes from the separate same-clock packet replay. [Dual-clock receipt](camera-stripe-cdc-result.json) · [Six-frame packet replay](../stripe_packet/README.md)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/stripe_cdc/test_av1_camera_stripe_cdc.py \
  "$STRIPE_CDC_RUN" --verilator "$VERILATOR"
```

Quartus Prime Pro 26.3 synthesized the standalone stripe reader and buffer for the Arria 10 GX 480. The report estimates 1,414 ALMs, 275 registers and zero DSPs. It inferred four 4,096 × 256 simple dual-port stores with 4,194,304 mapped block-memory bits. The Fitter will determine the physical M20K count and the timing of those stores. [Synthesis receipt](camera-stripe-arria10-synthesis.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/stripe_packet/prepare_arria10_stripe_probe.py "$STRIPE_SYNTHESIS"
(cd "$STRIPE_SYNTHESIS" && quartus_syn av1_camera_stripe_buffer -c av1_camera_stripe_buffer)
```

The P1 integration can hand the accepted `{slot,lease,Y,UV}` descriptor directly from the scaler completion to the codec-domain stripe packet path after checking the 1,920-byte pitch. The bridge uses the existing coordinated codec and memory resets. Retain the Bank A arbiter's locked AR grant and ID routing, and bind the existing Gray-pointer CDC constraints to the new hierarchy. Release the scaler slot only on a successful matching packet fence. An AXI read fault requires a drained error fence and packet abort or route recovery before slot reuse. The current composed packet path surfaces the fault and requires reset for recovery. Joint replay with competing scaler, H2C and C2H traffic, the packet-slot cap, routed timing and native board throughput remain separate acceptance checks.
