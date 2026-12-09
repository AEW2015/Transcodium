# P1 e049 Bank A write-readback retiming

The exact e049 named Bank A audit reports **−0.203 ns** setup from `verify_head[0]` to `verify_expected[17]` and **−0.112 ns** from `verify_expected[137]` to `mismatch_groups[2]`, both at the slow 900 mV, 100 °C corner. This overlay changes only the EMIF batch RTL and enables the new path for the Bank A 256-bit interleaved instance. The separate private reset release changes a different source file. [Bank A private reset release](p1-q116-bank-a-native-release.md)

The first cut prefetches the next three-bit verification tag when the current return retires. If the old tail is empty or the last queued return retires as another read issues, the accepted issue's tag bypasses the tag array into the prefetch register. The expected word and its byte enables are then selected from the frozen write pool using the registered tag on the existing operand capture edge. The actual return, tag and masks remain aligned. The data pool remains immutable through batch retirement and needs no added wide queue.

The second cut registers one masked mismatch bit per byte before the existing four group ORs. The extra valid stage carries the matching verification index. Both the write fence and idle wait for that stage and the original result stage to empty. Each return can advance the pipeline on consecutive clocks. The new compare stage adds one Bank A drain clock after the final native readback. It preserves AXI B ordering and uses the original operand capture edge. Bank B and non-interleaved instances retain the prior compare pipeline.

The directed comparison passes **eight consecutive** native verification returns and **four alternating** readback faults on each profile. Enabled-byte corruption produces the ordered error response, and masked-byte corruption is ignored. Raw reset with a comparison in flight cannot produce a stale B, and a fresh write drains normally. The 256-bit interleaved path returns the same **22 ordered B responses** and **two R responses**. Its last native verification return to first B grows from **6 to 7 clocks**. The 512-bit interleaved and 256-bit separated profiles remain cycle-identical. An independent tag ordering check covers **77,914** legal push/pop transitions, including **5,454** same-edge final-head refills. [Directed receipts and pinned path reports](p1-q116-bank-a-readback-directed.json)

In the next fit, the operand endpoint should launch from the local prefetched tag, and the masked byte bits should separate expected-data comparison from the group reduction. Measure the tag prefetch path itself and both setup and hold in each Bank A corner. The added drain clock is paid once per write batch in the directed test. Continuous encoder throughput needs a joined replay.

## Reproduction

`preview` emits only the retimed batch file. `compare` verifies the fitted and model source hashes and both original report paths. It compiles the existing AXI B/R scoreboard against the control and candidate in one Verilator build, with masked-byte and live-fault reset checks added. The named routed paths are evidence from the original e049 image. The candidate requires a new route and physical verification.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 stage_q116_bank_a_readback.py preview \
  "$E049_RUN" "$BANK_A_READBACK_SV"
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 stage_q116_bank_a_readback.py compare \
  "$E049_RUN" "$BANK_A_READBACK_PROOF" --verilator "$VERILATOR"
```
