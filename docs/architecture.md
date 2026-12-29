# Data path

1. The input port of core13 transfers 16 bytes per accepted beat, least significant byte first. Each picture has 7,200 beats in Y, U, V order. The block engine extends 240 visible rows to 256 internally.
2. The search reads banked reference strips and scores motion candidates. The row trellis charges spatially dependent vector differences. The selected vectors drive interpolated luma and chroma prediction before residual coding.
3. The tile engine folds the 16×16 luma transform and evaluates a bounded set of coefficients. A separate path prices chroma. The encoder measures trial packet lengths and commits one solution. Speculative trials must leave the receiver reference unchanged.
4. The final symbols pass through adaptive entropy coding and the native AV2 packetizer. Only the accepted reconstruction updates reference storage. The visible and padded image layouts are checked in the local simulation harness and decoder test.
5. The service model drains 350 native bytes per picture and admits at most 2,100 bytes before drain. A 30-picture cap is loaded at the start of each group. The 75 MHz encoder has 2.5 million cycles per frame before accounting for transfers.

## Interfaces

[Guard core](../rtl/guard/core13.sv) and [Foil core](../rtl/foil/core13.sv) expose the same simulation interface. Compile one profile together with common modules. The [testbench](../tests/core.cpp) checks sequencing and collects each reconstruction address once. Use STALL34=1 for deterministic pauses.

The [board wrapper](../fpga/inputs/board_top.sv) uses the [LPC7 transaction path](../rtl/common/lpc7_encode.sv) and preallocated host buffers. [av2_job](../rtl/common/av2_job.sv) recognizes header word seven equal to 1 for ordinary operation, or 0x34010000 plus the byte ceiling in the first job of a group. The native bitstream excludes DMA padding, checksums, cycle count and completion fence. The host never sends motion vectors or coded coefficients.
