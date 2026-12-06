# HEVC reference window with AXI refill forwarding

The motion-compensation stage requests up to nine adjacent, edge-clamped samples from one row of a committed 8-bit planar I420 reference. The reader fetches one or two aligned 32-byte words. Consecutive words occupy opposite cache banks. On the last refill the reader assembles the result directly from the returning AXI beat and the cached neighbor, saving a trip through the lookup state. A two-word miss can issue its second address as soon as the first response retires. [SystemVerilog reader](hevc_p_reference_window_axi.sv)

The caller supplies the packed surface base, plane, row, lane mask and clipped x coordinates. The memory port uses one 256-bit beat per request. Set ARLEN to zero, ARSIZE to five and ARBURST to INCR in the surrounding adapter. Keep the committed surface immutable while in use. Invalidate on buffer reuse or content change. Cancellation suppresses publication and drains any issued request through RLAST. A held response obeys backpressure.

## Replay

Run from the repository root with Python 3, Verilator 5, Make and a C++17 compiler.

```sh
python3 codecs/hevc/reference-window/test.py
```

The deterministic bench checks clipped edges, crossing a 32-byte line or 4 KiB boundary, both physical slots above 4 GiB, AXI and consumer stalls, erroneous responses and cancellation. Memory data is a function of physical address and epoch so a stale hit changes the expected sample. The test compares the complete request-address hash, cycle count and event counts to the archived forwarding run.

| UHD isolated test, 16 cache lines | Baseline | Forwarding |
| --- | ---: | ---: |
| Accepted requests | 2,456 | 2,456 |
| AXI reads | 2,783 | 2,783 |
| Cycles | 42,129 | 39,354 |

The 6.59% cycle saving is for this cache test. In the archived 12-picture camera RTL replay the P-picture reconstruction count fell a further 4.15% over the sparse-transform control, with identical AV1 output. The new AXI data-to-registered-result path still requires target timing closure. The source and bench originate in the Agilex 5 demo's `work/hevc/au9-reference-refill-next`; the comparison records both RTL hashes and the bench hash. [Unit trace fingerprints](comparison.json) · [Full-replay evidence](../../../benchmarks/agilex5/README.md)
