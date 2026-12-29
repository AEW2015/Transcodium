# Data path

1. The input port of core13 transfers 16 bytes per accepted beat, least significant byte first. Each picture has 7,200 beats in Y, U, V order. The block engine extends 240 visible rows to 256 internally.
2. The search reads banked reference strips and scores motion candidates. The row trellis charges spatially dependent vector differences. The selected vectors drive interpolated luma and chroma prediction before residual coding.
3. The tile engine folds the 16×16 luma transform and evaluates a bounded set of coefficients. A separate path prices chroma. The encoder measures trial packet lengths and commits one solution. Speculative trials must leave the receiver reference unchanged.
4. The final symbols pass through adaptive entropy coding and the native AV2 packetizer. Only the accepted reconstruction updates reference storage. The visible and padded image layouts are checked in the local simulation harness and decoder test.
5. The service model drains 350 native bytes per picture and admits at most 2,100 bytes before drain. A 30-picture cap is loaded at the start of each group. The 75 MHz encoder has 2.5 million cycles per frame before accounting for transfers.

## Interfaces

[Guard core](../rtl/guard/core13.sv) and [Foil core](../rtl/foil/core13.sv) expose the same simulation interface. Compile one profile together with common modules. The [testbench](../tests/core.cpp) checks sequencing and collects each reconstruction address once. Use STALL34=1 for deterministic pauses.

The [board wrapper](../fpga/inputs/board_top.sv) uses the [LPC7 transaction path](../rtl/common/lpc7_encode.sv) and preallocated host buffers. [av2_job](../rtl/common/av2_job.sv) recognizes header word seven equal to 1 for ordinary operation, or 0x34010000 plus the byte ceiling in the first job of a group. The native bitstream excludes DMA padding, checksums, cycle count and completion fence. The host never sends motion vectors or coded coefficients.

## Half2 motion refinement

[Half2](../rtl/half2/core13.sv) replaces the Foil controller and reuses the other Foil modules. Before the tile engine receives a motion field, the [refinement engine](../rtl/half2/engine42.sv) borrows the existing pixel ports. It ranks horizontal runs of up to eight 16×16 blocks with equal motion and tests up to 120 blocks. A power-of-two shift normalizes the luma error used for ranking.

The [interpolator](../rtl/half2/family42.sv) shares pixels among the center and eight half-pixel neighbors. The score combines squared luma error with horizontal and vertical residual gradients. The two best alternatives receive a chroma check. The [selector](../rtl/half2/choose42.sv) charges for motion differences before replacing the predicted pixels and vector. All these decisions run in RTL. The testbench monitors cycles and collects the output.

The extra stage takes 19,212 clocks plus 576 per tested block, 165 per run, 56 per winning block and 79 if fewer than 120 blocks are tested. A bypass takes zero extra stage clocks. Final frame cost also depends on how the changed predictions affect packet retries and the next frame's budget. See the [per-frame measurements](../results/half2-clocks.csv). Only Guard has a board target here.

## Coast2 motion and chroma experiment

The [Coast2 overlay](../rtl/coast2) combines the Half2 search policy with an eight-sample ranking pass and overlaps prediction writes with subsequent work. It replaces eight modules by basename in the Half2 build. The [timing table](../results/coast2-clocks.csv) includes the accelerated search and the cost of changes to subsequent encoding decisions.

The chroma trial compares the previous and current source means against the prediction. A stale edge can trigger an expanded chroma mask even if luma was skipped. A single extra dry pass measures the highest ranked offer on the retained coding parameters. The pass may spend up to four additional bytes, subject to the existing rate constraints. The original winner remains available. The committed length must match the measured length. The testbench provides no motion or mask decisions.
