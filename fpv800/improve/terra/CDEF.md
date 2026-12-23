# LPDDR4 follow-up for AV1 CDEF

An **in-place pass after packet release** is the next feasible experiment for H. Keep the existing bitstream for current hardware trials. The proposed pass requires RTL and changes the timing of verified reference commitment.

## Evidence and scope

- The [earlier H simulation](../../again/terra/README.md) encoded two 90-frame flight prefixes with a single luma preset, primary 12, secondary 4 and damping 5. With CDEF syntax enabled the model inserted the filtered reconstruction into prediction, honoring skip decisions. Both independent decoders reproduced the coded, padded pictures. Mean VMAF increased by 1.04, NEG by 1.13 and SSIM by 0.0101 before filter latency. These prefixes used earlier host conditioning and allocation.
- The [standalone 8×8 kernel](../../next/terra/kernel/README.md) previously matched the filter oracle on 57,344 patches. Its measured nominal service was 176 clocks. The kernel has no routed board connection.
- This study tests memory dependencies and scheduling with two **new H FPGA captures**, each 270 frames at 30 Hz. Neither capture carries CDEF. The controller, clock margin and resulting compressed rate remain to be measured after integration.

## In-place reference design

Keep the active prediction region intact. Finish the current raw write and readback checks in the inactive work region. Retain one skip bit per 16×16 block, 224 bytes per padded picture. On successful raw completion, release the packet with the new AV1 sequence and picture headers. Defer any new inter prediction until filtering and verified writes are complete.

1. Read raw 64-line stripes into a three-slot on-chip ring, keeping the preceding, current and next stripes available. Each contains 14 superblocks × 16 Morton-ordered records × 272 bytes. The 182,784-byte ring fits the capacity of four 64 KiB LRAMs in parallel for a 128-bit data port, subject to mapping. Store original columns and the chroma word without modifying the cache.
2. Traverse each 16×16 record and its four 8×8 patches. Use the 12×12 unfiltered window, including the two-pixel halo. Each 12-pixel column takes at most two 128-bit column reads. Use the coded 896×512 boundary to insert missing-neighbor sentinels. Copy skipped blocks and chroma unchanged. Assemble output columns locally.
3. Replace the work region in order and verify each write through readback. The raw predecessor stays in the ring while the next stripe still needs it. Commit the filtered bank only after every comparison succeeds. Any controller or verification failure must invalidate that candidate and force a key before another inter.

[ring.py](ring.py) repacked uncropped dav1d output and matched the hardware LAST check on all 540 frames. It sampled every ninth frame and all keys on those prefixes. For each selected frame it verified all 7,168 patches against an independent raster-window view, immediately corrupting the simulated backing stripe on retirement. All 458,752 windows matched, including sentinels. [Results](ring.json) cover 64 pictures. This test exercises raw data addressing and lifetime. It does not demonstrate integrated filtering.

## Timing model

[budget.py](budget.py) replays source timing and byte counts with the original 100,000-byte rolling admission policy and a 100-byte/ms FIFO. Each filtered packet adds two bytes for the preset syntax as in the earlier simulation. The model holds residual byte counts fixed. Real filtered references change prediction and packet length.

Each picture pays 7,168 active patches × 192 clocks, comprising 176 kernel clocks, 12 extra column read slots and four turnaround clocks per patch. A separate 34 × 1,792 clocks allows 128-bit input staging and output packing. The bus model adds three passes × 15,232 beats at 256 bits, eight clocks per 64-beat transaction, plus the largest observed sum of read and write wait clocks on each clip, or a multiple in the stress cases. At 30 Hz the raw read, filtered write and filtered readback add **43.87 MB/s** of logical bus traffic. Wait counts are a scenario input. Actual bus contention and turnaround depend on the new controller.

| Modeled strategy at 83⅓ MHz | Extra work per picture | Late / 540 | Minimum time before next input |
|---|---:|---:|---:|
| Inline before AV1 release | 18.46 ms | 486 | 5.72 ms |
| Background after release | 18.46 ms | 0 | 5.72 ms |
| Background plus 4 ms | 22.46 ms | 0 | 1.72 ms |
| Background with 4× waits plus 2 ms | 22.24 ms | 0 | 1.94 ms |
| Background plus 8 ms | 26.46 ms | 303 | −52.45 ms |

See [all scenarios](budget.csv). Slack includes packet admission. Queued work can accumulate across pictures. Delays exclude air-link losses, display scanout and receiver compute. Even a background implementation must avoid stalling the next encoder request.

**Integration gate.** The current software expects the hardware LAST digest in the same transaction as the AV1 packet. The proposed early release requires a second, generation-tagged filtered completion record, a flush after the final frame, and recovery if a released packet's local reference fails. The encoder must charge all extra syntax against the picture and sliding-rate limits. Recheck with stalled AXI, independent decoders on every filtered padded reference, and a fresh map, route and timing review before hardware. H's existing setup and hold margins are only 0.022 and 0.003 ns.
