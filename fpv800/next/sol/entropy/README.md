# Optional entropy command timing overlay

The F mix1 report showed −1.710 ns setup slack at the context EBR read enable, with 13 logic levels and 70.5% routing delay. The failing path originated at entropy command EBR DO14 and traversed the CDF address decoder before the same-address forwarding logic. The physical path crossed between columns 50, 143, 64 and 144. This patch is a source alternative for that path. No new timing result is claimed.

From `fpv800`, invoke `python3 -B next/sol/entropy/stage.py next/PRIVATE/rtl` on an exact staged F or H motion mix copy. It verifies hashes and replaces only `av1_residual_tile.sv`, `av1_adaptive_tile.sv` and `av1_cdf_bank.sv`. The previous queue accepted commands into a 64-slot buffer and delayed the visible write pointer one cycle. The overlay reuses that interval to decode the CDF address from a registered command. The 28-bit RAM record contains the 19 original bits and the nine-bit physical base. A new head forwards on its commit edge. If stalled, the same word returns from a clean synchronous read the next cycle. Full and empty credit, tile drain, input order and CDF adaptation remain unchanged. No protocol, memory-ingress or clock constraints change.

## Verification

To recreate the CPU-only tests from this directory, start with `bash ../joint.sh` after compiler cleanup, then run `bash build.sh`, `bash run.sh` and `bash compare.sh`. The verifier compares the prior and patched combined F codecs directly. All AV1 payloads stay in memory.

- [Paired codec test](parity.json) covers 24 native frames at 854×480, gain 1, cost 5, allocation 15 on 01 through a key at frame 14 and gain 5, cost 0, allocation 0 on 02. Every tile, LAST check, first-byte time, total clock count and motion monitor result matched.
- [Differential stress test](stress.log) compares the original RTL and patched RTL cycle by cycle. It checks commands, ready/valid signals, pointers, accepted CDF intervals, byte data, byte termination and RAM collisions. It includes sparse and dense arrivals, repeated contexts, direct bits, full buffers, long byte stalls, 40 completed tiles and 16 resets. The interrupted queues account for accepted commands without a matching issue. The patch forwarded 8,743 newly committed heads.
- [Simulation manifest](build/sources.sha256) identifies the exact codec sources used. The extra comparison modules are renamed copies of the frozen earlier versions. The build products were removed after verifying the recorded hashes.
