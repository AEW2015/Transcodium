# Retain B’s temporal prediction with one on-chip reference

**Codec simulation passed.** The on-chip prototype reproduced B’s ideal-interface simulation on 1,110 pictures with identical OBU bytes, tile traces and cycle counts. The primary 480p30 clip scores therefore transfer directly from that simulation. The 16 equally weighted scenes averaged 702.14 kb/s, 10.06 VMAF and 0.738 SSIM on the common 1080p grid. A had 3.64 VMAF and 0.686 SSIM. B’s earlier physical 480p30 implementation scored 10.04 VMAF. No new physical performance or routed resource result is claimed here.

## Why it fits

A codes all pictures intra. B includes the collocated reconstructed LAST predictor, with no search and no dependency on neighbouring reference blocks. Preserve B’s decoder-matched reconstruction loop, quantizer, entropy feedback and one-second refresh. The [RAM controller](last_ram.sv) replaces its external reference transactions. The next picture consumes each old block before overwriting that location. Reading a neighbouring location for future motion search would require checking this lifetime again.

At visible 854×480, the 896×512 coded canvas contains 1,792 16×16 blocks. A record has 256 Y samples, two chroma levels and 14 padding bytes, or 17 transfers of 128 bits. Keeping the existing format costs 487,424 bytes (476 KiB). Two copies are unnecessary. A full inter picture reads and writes this amount, giving a combined 29.25 MB/s at 30 fps. Keys only write. This is internal reference traffic, separate from raw source input and AV1 packets.

| Morton block index | Records at 480p | Required organization | Estimated resources |
| --- | ---: | --- | ---: |
| Even | 896 | 15,232 × 128 using 16,384 × 32 primitives in parallel | 4 LRAM |
| Odd | 896 | 30 banks, each 512 × 128 using four 512 × 36 primitives | 120 EBR |

The even and odd paths can operate in parallel on consecutive blocks. Writes have priority if a prefetch requests the same bank. The output register preserves data through a stall. On top of B’s original map the arithmetic estimate is **5/7 LRAMs and 149/208 EBRs**. The LRAMs use the project SP512K model. The EBR array is behavioural RTL with a block RAM inference attribute. Actual EBR packing, multiplexer delay, placement and timing require Radiant. The 360p mode uses the same arrays and shorter counters. The prototype accepts only 360p and 480p.

## Reproduction and limits

Use the existing B-derived RTL and saved fpv800 experiment inputs and traces. From the parent fpv800 folder run the following.

```bash
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
bash onchip/build.sh
"$PY" -B onchip/compare.py
"$PY" -B onchip/stalls.py
```

The [top](top.sv) connects the B codec directly to RAM. The testbench samples the reference ports and checks all 25,714,880 accepted 128-bit reads against the old two-array model. The model never drives the codec. [Parity results](parity.csv) cover 30 frames each from 16 videos and one previously recorded camera sample at both sizes, plus Bando frames 405–494 at 480p across a cut and key refreshes. The [additional stall test](stalls.json) periodically blocks the encoded-byte output on 30 Bando pictures. Both dav1d and libaom reconstructed the same 20,643,840 bytes as the FPGA model including the coded border. The stall test changes encoded bytes relative to the continuously ready sink.

The board integration should retain native input and tile output, remove host LAST fields and wrap the returned tile with B’s key/inter headers. Gate unsupported sizes. Reset counters on every frame while preserving RAM. Invalidate the picture after a failed frame, reset of the session, reference loss or resolution change. Require a key before resuming. These frame lifecycle checks belong in the board wrapper. Recheck packing and 250 MHz DMA / 83⅓ MHz codec timing, verify every replacement against independent decode, and repeat live and replay tests. The original fixed-length LPC7 envelope will still transfer padding unless its transport is changed.
