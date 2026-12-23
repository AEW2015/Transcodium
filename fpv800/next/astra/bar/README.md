# F BAR0 predecode candidate

This optional on-chip F overlay targets the 250 MHz path from `bar_addr` to `register_value`. It changes only `dma_bench_wide.sv`. The register count in the RTL increases by 13 one-hot select bits. A new route is needed to determine resource usage, setup, hold and clock coverage. This work included no synthesis, placement, board programming or hardware runs.

## Read timing

The original `dma_bar.sv` accepts an address in ADDRESS. It holds that address through FINISH_RX, configuration request and response, and every SEND beat. FINISH_RX captures the decoded address into `bar_match_q`. On an unmapped address every select is zero. Each selected field still reads its current value and the original `register_value` captures it at the same edge. The existing completions return the payload in word 3. No additional transfer or wait state is needed. Posted writes retain the original address, data and strobe paths.

Immediately after the address changes, the raw combinational read bus reflects the previous select for one clock. This is intentional. It prevents substitution into an interface requiring immediate combinational reads. Only the hash-pinned F completer is supported. Its reset clears the pending completion and a new request must re-enter ADDRESS before sending data.

## Evidence

Run these commands here to verify the frozen files, exercise the staging and digest rules, and repeat the single-CPU simulation with the local Verilator image.

```sh
sha256sum --check --quiet SHA256SUMS
python3 -B check.py
./verify.sh
sha256sum --check --quiet SHA256SUMS
```

The simulation tests in `tests.csv` passed across 2,425,343 clocks. It compares two instances of the original completer with the full original and modified DMA requesters. The video encoder is stubbed, PCIe DMA data movement is idle and the real BAR control logic receives the transactions. An additional pair of extracted read decoders receives changing synthetic status, including counter and generation high bits.

* All 1,048,576 ordered word-address pairs were probed directly. Each post-edge comparison uses newly selected data.
* The test sent requests across all 1,024 addresses, with both live synthetic and requester status, fast responses and randomized delays. It checked 8,453 completed reads, 4,274 posted write strobes and 48,878 transmit stall cycles. The read count excludes interrupted-request tests except their explicitly checked recovery reads.
* Every cycle compares completion data, parity, packet boundaries and handshakes. The simulation checks writes, frame ID readback, session reset, generation and busy. It applies 135 reset sequences, including interrupted reads and writes at varying offsets.
* These are finite two-state RTL tests. They do not demonstrate electrical reset behavior, full DMA traffic, PCIe link operation or physical timing.

`inputs.sha256` records generated simulator inputs before compilation. `sources.json` records the original source hashes, including the encoder interface used by the stub. Temporary simulator inputs and binaries are removed after the run.

## Candidate audit boundary

`stage.apply(rtl)` accepts a private F RTL copy and atomically replaces the checked DMA source. `predecode.patch` shows the full change. This directory has its own manifest. The shared codec overlay and its manifest remain unchanged.

| SHA-256 | Object |
| --- | --- |
| `cf17449f926e9502c90f211784db1cd8b0dd48bc11acf06e79216570125e229b` | Original F DMA |
| `6e6b53164c747d6d105c52f0c08e423c76b3b9a3aa0441ef5f5d3fa12ac009fa` | Candidate F DMA |
| `921225134ae350e59d3b2e57de3554e8742d39a2cae8baada7e5a5100b8e94f3` | Original with LPC7 unsplit change normalized |
| `6389c0fb1ff81b4387c62c8b22849bb46d2bc7d600fd1ae66f2d1f2663a0bb73` | Candidate after the same normalization |

The original `review/audit.py` rejects the candidate because its normalized DMA digest differs. If a dedicated F tag is chosen, `next/bench/cad.py` and `next/bench/audit.py` must restrict the extra delta to that tag and require the exact candidate hash. Only that tag should invoke `review_f.py --map F/build/map_TAG` with the same route and stage arguments as the original gate.

The separate gate checks the frozen original audit and control file, confirms the original DMA matches the R16Z normalization, reconstructs the precise tested candidate from that input, and requires the original completer. It supplies the pinned candidate normalization only to the original map check. The original route checks receive the original control. No persistent audit rules, board constraints, clocks, reset paths or inherited hashes were changed. The new digest rule passed local positive and mutation tests. It has yet to be tested against a mapped BAR candidate.
