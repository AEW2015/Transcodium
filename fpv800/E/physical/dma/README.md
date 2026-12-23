# DMA snapshot and BAR timing candidate

This experiment changes one file in private copies of the K and H split-APB RTL. [The patch](dma.patch) applies to exactly the original DMA and result FIFO hashes in [the source receipt](sources.json). The staged H and K DMA outputs are identical.

## Why the two changes

The older G seed 7 route reported −0.816 ns on the 250 MHz path from the 4 × 256-bit statistics FIFO to the captured image. The EBR alone contributed 3.501 ns of clock-to-output delay, followed by 1.185 ns of routing. A second path from BAR address bit 9 through the read multiplexor to `register_value[9]` missed setup by 0.764 ns.

* The snapshot FIFO uses the existing distributed-memory `result_cdc` implementation, with the same 256-bit payload, depth of four, Gray-pointer synchronizers, instance name, and permanently ready reader. Each accepted image is still captured as a complete generation. Both external three-stage reset-release pipes and all 512 snapshot payload registers retain the local reset behavior of the H/K split-APB design.
* The read address is decoded into 21 registered one-hot matches on the DMA clock. A mask and OR network selects live status data. The existing `dma_bar` holds the address while requesting the completer identity and sending three response headers. It continues to register live data through the original payload sampling edge. BAR writes do not use the registered matches.

A requester-only testbench that drives the internal `bar_addr` port directly must sample after one rising DMA edge. A pre-edge passive monitor must associate data with the previous accepted address. PCIe completion timing does not change in the tests.

## Verification

The [Verilator fixture](compare.sv) runs the original and updated statistics and BAR logic with two copies of the real 32-bit TLP completer. [The generator](prepare.py) extracts the corresponding sections from both source versions and verifies that the rest of each private source tree matches the respective APB baseline. Input signals stand in for the moving status counters and snapshot source. This simulation does not model the LPDDR4 controller, PCIe hard IP or AV1 coding lane.

[The run](tests.csv) passed 2,056 reads including all 1,024 BAR addresses with both live and steady inputs, 1,024 posted writes and 4,046 transmit stalls. It also checked 8,632 direct read samples, the response headers and parity, and every word of 3,489 captured generations on both paths. The clocks include the intended 3:1 ratio and faster or slower source stress cases.

During ordinary operation the snapshots matched cycle by cycle. In one directed stress case the sink clock was stopped, filling the four-entry FIFO and leaving a fifth packet waiting. The distributed implementation reclaimed the first released slot one AXI clock earlier because its source-ready comparison uses synchronized read pointers directly. That packet was visible three DMA ticks earlier when the sink resumed. Both outputs contained every generation in order. The host contract remains one snapshot read after completion, before submitting the next frame.

## Reproduce

`./verify.sh` runs the one-core, 460 MiB simulation under this directory. `python3 -B stage.py --prepare` creates the two private trees on a fresh checkout. For another isolated build, `python3 -B stage.py <private-rtl-directory>` changes only `dma_bench_wide.sv`. The input must already contain the split-reset revision and the reviewed FIFO. `inspect_map.py` reads existing Synplify netlists to confirm the inferred primitives. A new complete three-corner timing report remains necessary to establish physical timing.

[The netlist comparison](netlists.json) shows eight PDP16K blocks in the K map3 statistics FIFO. In both H and K map5, Synplify inferred 64 DPR16X4 primitives, 256 sink data flops and zero PDP16K blocks for the same FIFO. Each variant retained the 21 address matches and all 256 bits of each snapshot bank. These are synthesis results, with physical timing still dependent on the chosen placement.
