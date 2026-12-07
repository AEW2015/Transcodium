# SCU200 streaming ProRes to AV1

The grain workload exposes two different limits. Geto's two-slot image needed about 85 ms per picture from admission through publication, while two slots at 30 fps allow 66.7 ms of mean residence. With the codec already working on queued pictures, its simulated completion interval was about 30.7 ms. Removing the full-picture DDR barrier can lower slot residence. Sustaining 60 fps also requires a wider compressed-data path and more decoder work per clock. [Geto baseline and queue experiments](scu200-fpga-transcode-architectures.md#grain-experiments-on-geto)

## Fuse reconstruction, downscale and encoder statistics

The streaming pipeline consumes the ProRes IDCT's eight-sample, 10-bit planar beats in decoder block order. It performs the existing 4:2:2 to 4:2:0 conversion, rounded 2:1 box scaling and accumulation into 32×32 AV1 blocks as rows arrive. Line memories pair neighboring rows at each horizontal position. Each of the 2,040 output blocks stores three 20-bit sums. The accumulator needs 15,300 bytes of logical sum storage per picture, plus line memory. The encoder receives the sums through a ready/valid stream after the decoder accepts the whole picture. A rejected picture clears its partial sums before the next picture can commit. [Streaming codec RTL](../boards/scu200/source/rtl/prores/prores_transcode_stripe.sv) · [Downscale and accumulation RTL](../boards/scu200/source/rtl/prores/spatial_plane_sums.sv)

This preserves the restricted encoder's rounding, prediction, reference updates and entropy coding. The technique carries over to a higher-quality codec through stripe-local pixels and bounded filter halos. A general inter encoder also needs reconstructed references and residual blocks, so this prototype's three sums per block apply to the current encoder profile.

## Matched grain simulation

Both paths consumed two compressed UHD grain packets back to back with the same decoder and encoder settings and deterministic output stalls. The current pitched surface path used the repository's stressed AXI memory model. The streaming path received 4,107,530 and 4,107,934 compressed bytes in the same order and produced the same 14,930 OBU bytes. Libdav1d, libaom and the independent reconstruction oracle passed. A truncated packet was rejected before any AV1 output, and the same simulator instance then accepted the two valid packets.

| Metric | Pitched frame in DDR | Streaming ProRes |
| --- | ---: | ---: |
| First picture latency at a modeled 200 MHz | 53.755 ms | 31.646 ms |
| Second picture latency at a modeled 200 MHz | 55.111 ms | 33.001 ms |
| Interval between the two completions | 30.701 ms | 30.698 ms |
| Pixel AXI payload for both pictures | 51,425,280 bytes | 0 bytes |

The 22.1 ms latency reduction exceeds the approximately 18.3 ms reduction indicated by the two-slot native residence budget. Confirm this on the board because the simulated feed starts at the codec's byte interface and omits host ingress time. The completion interval shows that the decoder remains the throughput limit once consecutive packets are available. [Matched test runner](../boards/scu200/source/tests/run_prores_stripe.sh) · [Out-of-context Vivado flow](../boards/scu200/source/tests/route_prores_stripe.tcl)

The two-lane streaming design also passed queued XSim at 250 MHz PCIe and 200 MHz codec. Under the same simulated PCIe response latency and compressed DDR settings, the first fenced completion moved from 79.530 to 56.450 ms after submission. The simulation observed zero pixel AXI transactions and preserved the decoded AV1 output. A separate three-picture generated ProRes fixture reproduced the exact DDR-path AV1 stream and passed both stock decoders.

### Choose decoder lanes using grain

The larger change comes from using the latency savings together with sufficient entropy work per cycle. In the streaming path, three entropy lanes reduced the interval by 22.2% compared with two. A fourth lane saved 3,859 cycles, about 0.019 ms at 200 MHz. Both variants preserved the same OBU bytes. This establishes a three-lane candidate and gives a direct test for the next shared-stage bottleneck.

| Entropy lanes | Grain completion interval | Equivalent rate at 200 MHz |
| --- | ---: | ---: |
| 2 | 6,139,656 clocks | 32.58 fps |
| 3 | 4,774,883 clocks | 41.89 fps |
| 4 | 4,771,024 clocks | 41.92 fps |

These are two-picture codec-only measurements. At that input size, a 40 fps run needs about 164.4 MB/s of compressed data. The released single-outstanding PCIe path took about 26–27 ms per grain picture in native telemetry. That puts a native 40 fps run near the ingress limit even if the codec and scaler sustain it.

| Isolated codec at 200 MHz | LUTs | FFs | BRAM tiles | DSPs | Setup slack | Hold slack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Pitched DDR, two entropy lanes | 10,426 | 10,628 | 34.5 | 44 | +0.229 ns | +0.019 ns |
| Streaming, two entropy lanes | 14,634 | 10,021 | 36.5 | 44 | +0.193 ns | +0.041 ns |

The local sums and line banks trade 4,208 LUTs and two BRAM tiles for removing the pixel surface traffic. This comparison covers the codec cores. The board route also changes the memory interconnect because only the compressed packet mover uses LPDDR for video.

## What makes the next rates possible

| Objective | FPGA change | Proof before raising the claim |
| --- | --- | --- |
| Sustained 4K grain to 1080p30 and an unpaced 40 fps capacity check | Qualify the fused path with three entropy lanes. Retain the verified three-slot scheduler as a way to keep ingress ahead of two active codec pictures if slot residence still limits cadence. | Run the same grain and ordinary controls on Geto. Measure per-stage occupancy, host-readable cadence, 100 ms playout misses, and exact AV1 reconstruction. Extend to the 18,000-picture gate once the short run meets 30 fps. |
| 4K60 input or two 4K30 inputs | Deliver at least two compressed bytes per codec clock and pipeline independently coded slices to parallel entropy workers. Give reconstruction enough IDCT capacity and use a banked stripe accumulator to absorb the output. | A 4.11 MB frame at 60 fps needs 246.6 MB/s before overhead. The current one-byte 200 MHz input tops out at 200 MB/s. At 200 MHz the decoder and stripe stages must each accept a picture within 3.333 million clocks over sustained grain. |
| Two independent streams | Separate decoder slice state, encoder references and per-stream output credits. Share stateless transforms and scheduling as measured. | Test both stream cadences, coincident keyframes, stalled output and stream restart on the same image. |
| 4K120 | Feed four compressed bytes per codec clock for the same grain size and provision multiple reconstruction lanes with sufficient locality. Keep this as a sizing workload until the 60 fps route and quality gates are complete. | A 4.11 MB frame at 120 fps needs 493.2 MB/s. The stage budget is 1.667 million clocks at 200 MHz. A wider scaler alone leaves the codec work budget unchanged. |

Prototype the wider ingress at slice boundaries. Keep two or more DMA reads in flight against reserved buffer credits, deliver validated byte groups to each slice's entropy reservoir, and release rows from the transform pipeline directly into the stripe accumulator. Benchmark the parser, slice entropy, IDCT and encoder initiation intervals independently. Use the smallest worker count that meets the stage budgets under grain and held-out motion. The stock decoder and matched-rate quality oracles remain the acceptance checks for each codec profile.
