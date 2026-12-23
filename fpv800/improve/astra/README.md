# Shared input and host latency experiments

**Keep 64 neutral DWORDs per record for the current F and H hardware campaign.** Shorter records save about 0.76 ms on the tested keyframe. Inter frames already wait for the encoder. Shortening records also changed the generated AV1 stream. A separate host-only experiment avoided one 512 KiB copy per frame without changing packet bytes.

[Verified comparison](verified.json) · [Transfer contract](transport.json) · [Direct mock timings](direct.json) · [Synthetic microbenchmark](host.json)

## Transport

The source copies came from `F/build/map_view/inputs` and `H/build/map_ready/inputs`. `stage.apply(rtl, arch, pad)` checks the original and expected SHA-256 values, then changes only the DMA transfer length, request count and ingress record and completion counts in a private RTL copy. The two actual RTL files are `dma_bench_wide.sv` and `ingress_pair.sv`. The trailing 4,096-byte neutral guard page, all 1,792 Morton-order blocks, native 854 × 480 I420 samples, exact LAST checks and 524,288-byte output envelope remain in place.

| Spare DWORDs per block | Record bytes | Input bytes | Input DWORDs | 128-byte requests |
|---:|---:|---:|---:|---:|
| 64 | 640 | 1,150,976 | 287,744 | 8,992 |
| 32 | 512 | 921,600 | 230,400 | 7,200 |
| 0 | 384 | 692,224 | 173,056 | 5,408 |

`pack.Tiler(854,480,pad)` returns a ctypes array sized for the selected transfer backed by a full neutral legacy allocation. The replay checked every sample, edge extension and guard byte against both prior Python packers and the prior C tiler. Only the two reduced profiles need a different Linux input byte count and corresponding host count check. No kernel module was produced, installed or loaded. The compact layouts are simulation trials only.

### DMA cycles and output

The requester simulation exercised split and reordered PCIe completions, backpressure, status and fence handling, the F on-chip memory or stalled H memory model, and the complete codec. This table uses Bando frames 0 and 1 after the edge filter with Q160, gain 1, motion price 5, AQ 15 and allocation mode 6. Times divide clock counts by 250,000. They exclude software and transmission.

| RTL | Pad | Key ms | Inter ms | Inter input stall cycles | Key/inter bytes |
|---|---:|---:|---:|---:|---:|
| F | 64 | 4.731 | 5.063 | 75,412 | 3264 / 3284 |
| F | 32 | 3.965 | 5.063 | 302,592 | 3266 / 3285 |
| F | 0 | 3.965 | 5.063 | 531,840 | 3266 / 3285 |
| H | 64 | 4.731 | 5.301 | 134,446 | 3264 / 3284 |
| H | 32 | 3.968 | 5.307 | 363,001 | 3266 / 3285 |
| H | 0 | 3.968 | 5.307 | 592,249 | 3266 / 3285 |
| F with 11 motion candidates | 64 | 4.731 | 5.751 | 243,838 | 3264 / 3282 |
| H with 11 motion candidates | 64 | 4.731 | 5.991 | 303,223 | 3264 / 3282 |

The 39.9% byte reduction at zero padding removed 458,752 nominal input cycles. Extra input stalls accounted for 456,428 of those cycles on the F inter frame and 457,803 on H. The two compact profiles yielded identical simulated streams to each other. Their keyframe and reconstruction differed from the 64-pad baseline. The pressure logic in `last_stream.sv` samples emitted bytes at dispatch, so its decisions can depend on input pacing. No causal claim about a specific block or quality gain follows from this pair.

The earlier Sol prefilter was also replayed on all six transport combinations. At 64 pad words the streams and traces matched the frozen earlier P6 simulation exactly. For the separate edge-filtered 64-pad baseline, the two decoded checks differed from the archived physical `focus` run beginning at frame 0. Preserve the distinction between simulation equality and physical captures. Both decoders independently reproduced all 974,848 simulated LAST bytes for each key/inter pair.

The independent 11-candidate overlay used digest `62b0856e956255dabcdbf67952eaff9fcdc36db8c507d47651334b2a0bdcfff3`. Each inter picture selected the new offsets 68 times to the left and 28 times to the right. The replay monitor checked every selected address and data beat against the previous frame. The additional search took about 0.69 ms per tested inter picture.

All 64 negative cases rejected as expected across the eight builds. They covered mismatched lengths, cold and reset inter frames, both guard ends, first and last nonempty block padding, and H readback and prior-reference faults. Zero-pad layouts have no per-block neutral regions to corrupt. Late rejections allow only the existing all-zero output prefix. These tests do not measure hardware timing closure or rate over a full scene.

## Host-only output handling

The private `submitF.py.patch` and `submitH.py.patch` diffs allocate a zeroed bytearray for each synchronous return and pass its address directly to the ioctl. A typed completion retains the buffer. This removes `ctypes.Array.raw`, which otherwise copies 524,288 bytes. Each result owns a distinct buffer. The buffer remains mutable, so the proposed interface is for the existing single-owner synchronous consumer. The parser, completion fields, zero checks, packet formatter and H telemetry completion validator are unchanged. No live bench source changed.

`direct.py` replays exact Verilator responses through the stock and proposed methods with an in-process stub, alternating their order randomly on CPU 5. It checks the entire input and zero-initialized destination, both output packets, independence across successive calls, H completion validation and six malformed completion fields. The delayed trial sleeps 5 ms before copying the full envelope to emulate waiting inside the driver. Timings exclude that sleep and the stub copy. The combined statistic measures the sum of pre- and post-ioctl work on each trial, including the tiler.

| 300 delayed trials per method | Original post p95 | Fresh post p95 | Original combined p95 | Fresh combined p95 |
|---|---:|---:|---:|---:|
| F | 203 µs | 123 µs | 576 µs | 558 µs |
| H | 175 µs | 129 µs | 585 µs | 515 µs |

`host.py` separately tested synthetic completions using recorded packet sizes and IDs. All 272 malformed-envelope cases per encoder were rejected. A header cache matched the existing formatter over sizes 1–8,192 for key and inter frames. The cache is omitted from both proposed diffs. These are local CPU measurements and vary with host load. A hardware rerun would be needed to confirm any actual reduction to delivery latency.

## Reproduction

Run from this directory with the original local container image, benchmark sources and notebook Python environment. The commands need no FPGA. The independent build jobs use one CPU and 1,200 MiB each. Keep the simulator executables until finishing `direct.sh`.

```sh
sha256sum --check --quiet SHA256SUMS
python3 -B audit.py
./tiler.sh
./both.sh
./motion.sh
./verify.sh pair F64 H64 F0 H0 F32 H32
./verify.sh edge F64 H64 F0 H0 F32 H32 F64_sol H64_sol
./verify.sh faults F0 H0 F32 H32 F64 H64 F64_sol H64_sol
./host.sh
./direct.sh
python3 -B audit.py
```

The source manifest and raw measurement summaries are retained. Input frames, reconstructed pixels, AV1 media, generated model sources and simulator binaries are excluded. Repeating host benchmarks changes their timing records.
