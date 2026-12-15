# Wide CPR3 transfers for SCU200

The [real-time overlay](../realtime.py) runs this directory's `apply.py STAGED_ROOT` after the compact [cam3 transport](../transport/README.md). It also adds second-command prefetch. The source camera mode stays `paired-fast`. The generated block design uses 68 result bits at the encoder, clock-domain bridge and PCIe application. It retains the cam3 BAR, four-byte input request, two host queue entries, 187.5 MHz codec clock, 125 MHz PCIe clock and 256-bit AXI bus.

[The paired reader](paired.svh) sends AV1 bytes with count 1, then uses count 8 for I420 and the 64-byte CPR3 footer. It walks the source surface with up to four ordered bursts outstanding and up to four 32-byte beats per burst. The plane pitch skips LPDDR end-of-line padding. All 1,088 coded rows and the corresponding chroma rows remain in the packet. Source base and row pitches must be 128-byte aligned. A 16-beat distributed FIFO decouples memory responses from stream backpressure. During a soft abort, an offered AXI request stays stable until accepted and all outstanding responses drain.

[The PCIe packer](pack.svh) combines arbitrary AV1 byte lengths with eight-byte raw and footer transfers. It holds the high zero to seven bytes for the next aligned word. Four words make one host line. A second line can assemble during the two PCIe write beats for the previous line. Only the terminal line is zero padded. The final readback fence covers the last posted line. A beat that crosses host capacity can write only its in-bounds bytes. Illegal counts cause a queue reset after any earlier writes are fenced.

## Offline checks

Run from the camera project. Both scripts use temporary copies of the supplied tree and can also start from a pristine staged paired-fast build.

```sh
bash ports/su65/fastdma/test.sh "$staged"
bash ports/su65/fastdma/prefetch.sh "$staged"
```

The first run exercises the original wire-level BAR and DMA regression then sends synthetic data from the actual CPR3 reader to the actual requester through a behavioral 64-entry FIFO. It checks each read address, every transferred byte, all 32 possible prefix alignments, reset during a held AR, and an AXI response error with four outstanding reads. The full-size test uses a 10,874-byte simulated AV1 prefix, 3,133,440 raw bytes and 64 footer bytes. First response eligibility is 48 to 56 codec cycles after each accepted AR. PCIe readiness stalls one cycle in seven plus the first 11 cycles of each 511-cycle interval.

The second test queues two commands with distinct input and output addresses and capacities. It checks pending data during the second command, a corrupt second command, cancellation across an epoch change, a final wide transfer crossing capacity and an invalid width after a posted line.

```text
PASS all 32 prefix alignments, pitched raw, CPR3 metadata and padding
PASS abort with held AR, RRESP failure with four reads outstanding and recovery
PASS CPR3 raw=3133440 prefix=10874 footer=64 cycles_to_fence=598085 bursts=25024 max_pending=4
PASS second cam3 request prefetched, first output stalled, distinct slots, failing second command, epoch reset
PASS wide beat crossing capacity and malformed transfer after posted data
```

The 598,085 clocks measure from the final accepted AV1 byte to the readback request, about 3.19 ms at the target clock. The test uses a modeled memory responder, clock crossing and PCIe endpoint. It excludes encoding, readback completion latency and host processing. Hardware throughput and image quality require separate board measurements.
