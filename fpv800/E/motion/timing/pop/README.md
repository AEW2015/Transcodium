# Registered LPC7 result pop

This private variant targets the 250 MHz path through the DMA engine's output-ready logic and the result FIFO's sink clock enables. The original F seed 5 routed setup report places the start at `state_reg[2]` and the worst sink at `results/sink_data[9:8]`. Its slack is −0.360 ns at 100 °C. All 47 failed hot endpoint rows drive the result FIFO. Seed 3 instead failed a reset crossing, and seed 7 has several failing paths. This change targets only the result path.

## Protocol

* The serializer sends the low DWORD of each valid 64-bit result first. During that handshake it latches the upper DWORD and the end marker, then issues one registered read acknowledgment on the following DMA clock.
* The held DWORD stays valid and stable until accepted. Neither the FIFO's next word nor an empty FIFO changes it. The final upper DWORD also advances the true payload length before padding.
* With uninterrupted output, that acknowledgment coincides with the original upper transfer. During a stall, the FIFO can free one slot earlier while the high DWORD remains in the serializer. Frame size, byte ordering and envelope footer are identical. Completion cycles may differ under backpressure.
* The change uses 34 bits of new RTL state. It leaves the original asynchronous FIFO, Gray pointers, all reset synchronizers, frame descriptors, geometry, DDR wiring, clocks and constraints in place. There is no change to the DMA requester.

## Evidence

[The test](test.cpp) drives the exact FIFO source from the six maps and the DMA serialization logic extracted from each family of `lpc7_encode.sv`. Both versions were tested on the same deterministic fixtures. The producer and descriptor-ready signals are test inputs. No AV1 encoder, DDR controller, PCIe endpoint or physical board is in this test.

[All 38 trials](tests.csv) passed. Each of 19 cases ran with both the original and registered implementation. The checks include aligned and offset 3:1 and 1:1 clock edges, drifting phase, the 61,440-word zero prefix, full FIFO pressure, the maximum 65,534-word payload, an oversized payload, faults, reset and cancellation both before and after the registered acknowledgment. Each successful case checks all 131,072 DWORDs including the footer, hold stability and the number of FIFO removals. The aligned pressure case delivered all data with 49,351 stalled upper cycles and 26,360 FIFO pops while the sink was stalled. With no stalls, the 61,804-word fixture finished at the same cycle under both versions.

[The source check](checks.json) verifies the original map manifests and the identity of seven untouched inputs across E, F, G, H, J and K. It rejects a deliberate modification of the original serializer and crossing input for each design. The [two generated module hashes](variants.json) distinguish internal and DDR wiring. No active files were touched. The physical timing benefit remains unmeasured. Existing physical review pins the exact original module. Adopting this variant requires an independent review of that new source identity and a new map, complete place and route, three-corner STA, CDC and requester checks.

## Reproduce

Run `./verify.sh` in this directory. The script checks for more than 4 GiB of available host memory and runs one 460 MiB Verilator container. To stage a future independent copy after all architecture-specific wiring has been generated, run `python3 -B stage.py <private-rtl-directory>`. The input must match a reviewed family and the original result CDC. Only `lpc7_encode.sv` changes.

[Internal diff](variant/internal/pop.patch) · [DDR diff](variant/ddr/pop.patch)
