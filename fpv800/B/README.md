# B · Chained LAST in external host RAM

This branch derives a single AV1 encoder lane from Transcodium commit 6086809. The CertusPro-NX PCIe Bridge addresses host RAM over LPC7. No on-board DDR IP is required. The hardware path has no scaler. Inputs are separate native I420 images at 640×360, 854×480, 960×540, 1280×720 or 1920×1080. The host supplies neutral right and bottom padding to an integer number of 64×64 superblocks. Decode at the coded size, then crop the visible rectangle from the top left.

## Signal path

* `stage.py` derives `last_stream.sv` and `last_worker.sv` in `gen` from `su65_av1_stream.sv` and `su65_anchor_worker.sv`. `fpv_last.sv` selects one transform lane. The remaining lanes and both spatial scalers are absent from synthesis.
* The key uses intra DC. Inter pictures read collocated reconstructed LAST samples and code their residuals through Transcodium's 16×16 luma DCT, quantization, inverse DCT, 8×8 chroma DC and adaptive entropy stages. The existing fixed-tile AV1 syntax selects identity GLOBALMV. There is no motion search or future reference. The unfiltered reconstructed reference is local to the decoder and shared with the next encoder invocation through host RAM.
* Each input block has a 384-byte native source record and a 272-byte reference record in superblock/Morton order. The stored reference consists of sixteen 16-pixel luma columns and two constant chroma levels. Padding brings the record to seventeen 128-bit beats. The RTL waits for the replacement to drain before starting the next block, and commits a sequence only after a complete envelope. For a key the previous-reference slot is zero-filled on the host and ignored by the lane.
* Rate pressure follows tile bytes already sent by the entropy engine. The target increments by a Q12 byte step for each block, with nominal budget `floor(100000 / FPS) − 64` and a further 135-byte head start for the feedback controller. Each additional 16-byte excess raises suppression by one step up to 14. The hard threshold selects zero levels for subsequent blocks. In-flight tokens, mandatory syntax and OBU headers can still overshoot. Use measured native packet bytes. The board uses Q160 and selects 30, 24, 20 or 15 fps in the host frame ID. The simulator also supports Q120.
* A key refreshes every reference slot. Each following picture refreshes slot zero using a host OBU header adapted from the local Transcodium quad temporal prototype (`pcie_av1/build/av1-prototypes/quad/ladder/improve/temporal/native.py`). The default interval in the tests is one second. If the receiver drops an encoded packet, the chain may diverge until a new key arrives. On a transport fault invalidate LAST, reset the session and restart with a key. Select frames before encoding when reducing cadence.

## External memory accounting

| Size | Blocks | Core LAST bytes per direction per inter | LPC7 sessions per picture | Useful replacement bytes on C2H |
|---|---:|---:|---:|---:|
| 360p | 960 | 261,120 | 1 | 261,120 |
| 480p | 1,792 | 487,424 | 1 | 487,424 |
| 540p | 2,160 | 587,520 | 2 | 570,240 |
| 720p | 3,840 | 1,044,480 | 2 | 1,013,760 |
| 1080p | 8,160 | 2,219,520 | 5 | 2,154,240 |

`lpc7u.py` packs up to 1,920 consecutive blocks into each 3,133,440-byte input and validates each 524,288-byte response. The return payload for larger profiles omits eight unused bytes from each record. Only the final session contains the entropy tile. Keep one descriptor open with the same frame ID across segments. The encoder preserves the CDF, quantizer, predictor and queue state across all segments of a picture. The host must wait for all segments before using the next reference. The physical envelope payload is 3,657,728 bytes per transaction before PCIe headers regardless of frame type. Distinguish that traffic from useful reference bytes and the 800 kb/s link payload.

## Implemented board design

The combined endpoint, DMA, control, codec and memory logic mapped to 25,435 LUT4s, 17,385 slice registers, 29 EBRs, one LRAM, 153 MULT9 equivalents and 16 ACC54s on an LFCPNX-100 LFG672. Both routing attempts used the same mapped database and unmodified 250 MHz DMA and 83⅓ MHz codec clock constraints. Radiant 2026.1 completed both attempts with zero unrouted connections. Only seed 5 passed the full timing check.

| Seed | Setup slack at 100 °C | Setup slack at −40 °C | Hold slack at −40 °C | Outcome |
|---|---:|---:|---:|---|
| 5 | +0.240 ns | +0.201 ns | +0.026 ns | DRC clean, bitstream generated |
| 8 | −0.372 ns | −0.133 ns | +0.011 ns | Rejected on the encoder reset path, no bitstream |

The seed 5 timing report covers 121,562 of 121,572 counted connections (99.9918%). The ten uncovered terminals match the inherited PCIe status, LED and reset wiring after expanding a grouped reset pair. Radiant ignored the `async_reg` attributes. The checks inventory named synchronizer endpoints and leave physical metastability analysis open. See the [timing review](../review/README.md) and the local reports `build/route2/audit.json` and `build/route2-s8/audit-sta.json`. The selected bitstream SHA-256 is `307d3d4e46f088968b40bdcfcc434f0ae596660a09308826571340e376983100`.

## Reproduce

Run in this directory with the experiment's NumPy and FFmpeg environment. `build.sh` and `build_board_sim.sh` use the existing offline `cpnx-rtl-cosim:26.04` image. The first simulation supplies native luma rows and rounded chroma means on demand with ideal 128-bit handshakes. Four reset cycles precede the timed core interval. Its cycle counts exclude PCIe, the host and transport. `B_STALLS=1` adds memory and byte backpressure. `B_RECON` names an optional full decoded-size I420 reconstruction dump.

```sh
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
./build.sh
./test.sh 640 360 3 160
B_STALLS=1 ./test.sh 640 360 35 160
"$PY" -B encode.py build/test-360-160.i420 640 360 30 build/smoke
./build_board_sim.sh
"$PY" -B test_unified.py
"$PY" -B pack_test.py
"$PY" -B test_sessions.py
"$PY" -B test_fast_submit.py
```

`test_unified.py` simulates the full `dma_bench_wide` path with LPC7 control, clock crossings, reordering, stalls, and ordered multi-request feedback. The checker reconstructs all pixels from the returned RAM records and compares to strict libdav1d and libaom decoding including padding. The test uses the first three frames of Bando. The 360p/480p-only prototype in `build/map` and its `lpc7b.py` adapter precede the unified design. Only the unified build uses the following procedure.

```sh
./map.sh map2
./route.sh map2 route2 5
./route.sh map2 route2-s8 8
```

Use fresh output names on a second run. The scripts assume the licensed local Lattice image, the IP wrappers under `MAP_Z` or its local default, and the Transcodium evaluation machine's license path. These steps have no programming side effect. Hardware selection and testing belong to the parent experiment. The STA checker in `../review` compares the actual unconstrained connections to the existing design and checks three timing corners before DRC. See each route's own reports for closure and remaining limitations.

Simulation and board packet bytes can differ. The causal controller receives entropy feedback relative to block dispatch, so DMA and memory backpressure can alter subsequent coefficient selection.

## Additional checks and recovery

Run `python3 -B test_sessions.py` after the unified regression to replay the three complete pictures for each resolution without a reset, comparing every resulting envelope with its original. `python3 -B test_fast_submit.py` exercises the optimized synchronous submit path on a simulated ioctl, including malformed responses, exception handling, output-buffer lifetime and concurrent per-thread storage. The stock driver and camera require separate physical tests. The fast submit path reuses the request and destination buffers and borrows immutable input bytes through the driver's synchronous input copy.

If the terminal detaches while a container is routing, let the original job finish. `resume.sh route2` and `resume.sh route2-s8` require a completed vendor PAR report and matching mapped database before running the remaining stages. A detached client log is retained as `par-truncated.log`, and `par-provenance.txt` identifies the recovered report.

## Separating board latency

`python3 -B service.py > service.csv` replays both architectures from the 30 Hz primary file tests and independent camera sessions. The [timing breakdown](service.csv) pools 16 × 30 frames for each file profile and the coded pictures from each 90-capture live session. Counts of late pictures use the coded count as the denominator. Skipped camera captures are the difference between source ticks and coded pictures. The script checks file hashes and timestamps and compares the 50 ms counts and p95 end times to the scorer when its reports exist.

* `to_first_ioctl` spans native frame submission through packing and request setup. Live timing starts at camera dequeue, so this measure also includes any intervening queue, capture logging, and host resizing work.
* `dma` sums the measured driver intervals for every request in the picture. The driver starts its timer before enabling bus mastering and ends it after completion processing. The interval includes DMA, FPGA processing and polling.
* `ioctl_other` is the first ioctl entry to last ioctl return, less the summed driver intervals. It includes kernel input and output copies, checks, and other calls outside the timer. Multiple B requests add user-space work and scheduling between calls. The traces cannot separate those gaps from the kernel work.
* `after_ioctl` includes the final output-buffer copy, validation, AV1 wrapping and B feedback assembly. These four intervals sum to measured `service`.
* File replay adds a modeled encoder queue at the requested source cadence. Live service already contains any delay after dequeue. Both cases then add the modeled FIFO wait and 0.01 ms per payload byte at 800 kb/s. Means add across stages. Percentiles are calculated separately and cannot be summed.

The disjoint late counts first count pictures exceeding 50 ms from measured DMA and serialization alone, then additional misses after including host work, then additional misses from modeled queues. `late_if_save_1ms` and `late_if_save_2ms` recompute both queues after hypothetically shortening each measured service interval by up to 1 or 2 ms, with measured DMA as a lower bound. `late_if_dma_only` removes all remaining overhead outside the DMA timer. The sensitivities hold packet bytes and selected frames fixed, including live skips. They estimate the available headroom. They do not measure a faster implementation.
