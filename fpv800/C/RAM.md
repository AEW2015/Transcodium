# C reference memory and restart tests

The [board implementation](IMPLEMENTATION.md) records the memory mapping and resources. This note describes the handshake and what was actually tested in [last_ram.sv](last_ram.sv) and [ingress.svh](ingress.svh).

## Read credits and overwrite ordering

C stores one reconstructed LAST picture. A block's previous 17 beats have already reached the B lane by the time it produces the first replacement beat. Only that block is needed to form its predictor. Its replacement can therefore occupy the same addresses. The board RTL preserves this property for collocated prediction. The [separate motion experiment](motion/README.md) would require a cache to extend the lifetime of overwritten neighbours.

* The codec's frame reset clears the address counters, queue and valid bits. The RAM contents persist. Keys skip reads. Inter pictures stop prefetch at exactly 16,320 beats for 360p or 30,464 beats for 480p.
* The memory controller counts issued reads minus responses consumed. Four credits cover the registered command, synchronous memory, grouped bank selection and output FIFO. A response accepted in the current cycle returns its credit immediately. Until acceptance, the FIFO head remains unchanged.
* Writes have priority on a parity conflict. A read for the other parity may proceed simultaneously. Commands, bank selectors and the registered write payload travel together. The physical ports never need defined read-during-write semantics. The top-level guard requires the final registered write to drain, the expected write count and the full inter read count before acknowledging the tile.
* The wrapper marks the picture uncommitted as soon as it accepts a descriptor. It publishes a valid LAST only when the final footer word transfers. A size change or lack of a committed reference requires a key. An ingress failure locks out new submissions until session reset. Host-detected loss, DMA completion failures and receiver discontinuities also require the host to invalidate the sequence and restart with a key. The encoder cannot discover a downstream loss by itself.

## Reproduction

Run these tests from the C directory on the local Docker installation with the mapped design and staged RTL already present. Neither command opens a device.

```sh
./ram_test.sh
./lifecycle.sh
```

The [RAM-only bench](ram_test.cpp) compared full 128-bit words, including arbitrary values in the padding positions. It completed 402,417 reads and 495,910 writes with 172,900 simultaneous transfers and 189,870 held response cycles. Separate read-only and write-only bursts took 2 × word count + 4 cycles together. Competing reads and writes can take longer because of parity conflicts. Both geometries passed randomized stalls, partial overwrites, frame resets and new key initialization.

The [lifecycle bench](lifecycle.cpp) drove the mapped ingress source through six interruption cases. At each geometry it asserted a fault or reset after 399 replacement beats, then separately reset while holding the final footer under backpressure. Inter submissions after reset and size changes were rejected. After a clean restart, the same synthetic key and inter inputs reproduced all output words, including both reference checks, exactly. This test also monitored physical command parity and held output stability. The direct bench injects an ingress fault. The LPC7 shell normally handles faults via the encoder reset path.

See the [full requester checks](verify/README.md) for end-to-end transport coverage and independent decoder comparisons. On hardware, the returned 128-bit check covers the accepted replacement stream. A matching check is evidence about that stream. It cannot expose every possible error in RAM contents or later reads.
