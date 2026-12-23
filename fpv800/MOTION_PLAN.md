# 800 kb/s AV1 on CertusPro-NX with internal RAM versus FPGA-attached LPDDR4

**Decide whether onboard LPDDR4 is worth its latency and FPGA cost for the pilot stream.** Compare two builds of the same single-stream encoder at 854×480, 30 fps. One keeps all reference pixels in the FPGA's EBR and LRAM. The other stores them in the board's LPDDR4 through an FPGA memory controller. Keep a 640×360p30 control, then evaluate 960×540p30 on each design that fits.

Work from `/home/lori/Transcodium-CertusPro-AV1/fpv800`. These experiments are local additions to Transcodium commit `60868099b4abf2f788a03e3ea7abb7b4c8f450b6`. The published four-stream encoder is all-intra.

## Design constraints

- PCIe carries native 8-bit I420 input, compressed output, control and telemetry. Pad to the existing 64-pixel grid and crop after decoding. No FPGA downscaling.
- **Zero reference-picture bytes across PCIe.** Exclude host DRAM from the encoder's prediction loop in every run. Do not use the historical B host-memory adapter, host caching or a fallback to host buffers. Verify both directions in requester traces and hardware traffic counters.
- Keep motion search, mode selection, residual coding and reconstruction in RTL. Use past pictures only. Preserve 30 fps throughout the main comparison.
- Target 800,000 bits/s including AV1 headers. At 30 fps the average allowance is 3,333 bytes per picture. Check every rolling second against 100,000 bytes and report pacing delays.

## Matched test matrix

| Previous reconstructed picture (LAST) | Same-position predictor | Nine-position motion search |
|---|---|---|
| Internal EBR/LRAM | Reproduce [C](C/IMPLEMENTATION.md) | Add a stripe cache to protect old pixels |
| FPGA-attached LPDDR4 | Replace only C's reference store | Feed the same search unit from prefetched stripes |

Run the left column first to isolate memory cost. Compare the two columns within each row to measure the benefit of motion search. Fix source hashes, 272-byte block layout, one LAST picture, Q160, 30-picture key interval, rate controller, non-memory clocks, PCIe descriptors and delivery model. Use the same stripe order and depth in the two motion builds. Keep [A's intra-only baseline](A/README.md) and [D's transport changes](D/IMPLEMENTATION.md) separate.

## Internal-memory baseline

The [C full-file hardware results](C/results/profiles.csv) cover all 16 videos and 14,850 pictures per size. These are clip means on the 1080p30 presentation timeline, with pooled delay percentiles and total late pictures.

| Native input | Output fps | Mean kb/s | VMAF | SSIM | Modeled p95 delivery | Late at 50 ms |
|---|---:|---:|---:|---:|---:|---:|
| 640×360 | 30 | 674.79 | 9.16 | 0.7486 | 46.99 ms | 0 |
| 854×480 | 30 | 716.39 | 11.79 | 0.7332 | 47.77 ms | 3 |

Delivery includes measured service time and modeled serialization over the 800 kb/s link. It excludes exposure, radio transport, receiver decode and display. Keep live camera measurements separate. The table contains only internal-memory results. The combined PCIe, LPDDR4 and AV1 build still needs hardware validation.

## Two reference stores behind one codec

Create separate build and evidence directories. Adapt [C's staging script](C/board.py) after its baseline hash checks. C reuses the [generator](B/stage.py) and [codec wrapper](B/fpv_last.sv) from B as source code only. Retain [C's PCIe ingress](C/ingress.svh). Select the reference store at synthesis time behind the same read, write, drain and frame-commit interface. Feed one source manifest per variant to Verilator and Radiant.

### Internal EBR/LRAM

Keep [C's in-place RAM](C/last_ram.sv) and [overwrite ordering](C/RAM.md). Read each old block before replacing it. For motion, retain all neighboring old pixels still needed by Morton traversal. At 480p, prefetch six rows of 56 blocks, keep two rows when advancing a 64-line stripe and refill four. Test bank conflicts, backpressure and interrupted updates. Force a key after an incomplete in-place write.

### Onboard LPDDR4

The [CertusPro-NX PCIe Bridge Board](https://www.latticesemi.com/Products/DevelopmentBoardsAndKits/CertusPro-NX-PCIe-Bridge-Board) provides LPDDR4. Check the actual board revision, U6, DDR reference clock and data-lane mapping against the [board guide](https://www.latticesemi.com/-/media/LatticeSemi/Documents/UserManuals/1D3/FPGA-EB-02056-1-1-CertusPro-NX-PCIe-Bridge-Board.ashx?document_id=53740#page=25). Start with the local tester at `/home/lori/lattice/examples/certuspro-nx-pcie/lpddr4_tester/`.

Use the tester's lessons 0, 5 and 10, controller `ip/lpddr4_mc/lpddr4_mc.ipx`, corrected DQ mapping in `source/certuspro_lpddr4_step1.pdc` and initialization sequence in `source/lpddr4_apb_init_debug.sv`. The tester targets the commercial 672C part. Rebuild for the encoder's industrial **LFCPNX-100-9LFG672I**. When merging the tester pin map with the [PCIe constraints](../rtl/bridge.pdc), preserve the DDR clock at AB19 and the 1.1 V banks 3 and 4. Give the M3 reset and R5 link LED a single owner each.

1. **Bring up the controller with PCIe active.** Verify PLLs and clock crossings between the codec and AXI domains. Hold requests until training completes. Read back address-tagged patterns in both reserved picture regions before encoding. Repeat under simultaneous PCIe traffic.
2. **Keep two regions in LPDDR4.** Read the committed LAST picture and write the new reconstruction into a separate region. Only the old picture is a prediction reference. At 480p reserve at least 487,424 bytes per region, 974,848 bytes total before alignment. Swap them only after successful write responses, visibility of all writes and frame commit. Discard incomplete generations on errors.
3. **Use local bursts.** Pack pairs of 272-byte records into 17 beats on the tester's 256-bit AXI port. Split bursts at 4 KiB boundaries. Prefetch into an on-chip stripe cache and buffer reconstructed writes across clock domains. Reuse each stripe for all candidates. Count burst bytes, refresh stalls, queue occupancy, starvation, write drains and p99 read latency.
4. **Prove which memory served the codec.** Check reference addresses and data against a simulator scoreboard. On hardware record calibration, AXI read/write counts per frame, reference checksums and PCIe transfer counts. Test timeout, retraining and stale-response recovery. If the physical controller cannot be validated, report the LPDDR4 case as unverified and retain simulation results separately.

At 480p, reading and writing one complete reference per inter picture requires **29.24544 MB/s** at 30 fps. One key every 30 pictures reduces the logical average to **28.758016 MB/s** because keys skip reads. Report measured AXI traffic and PCIe traffic separately. These estimates exclude burst padding and extra fetches.

## Shared motion implementation

1. **Integrate the [nine-candidate selector](C/motion/aligned_sad.sv).** Compare each 16×16 block at horizontal and vertical offsets of −16, 0 and +16 pixels. Mask invalid candidates and favor the center on ties. Overlap search with the preceding transform. Retain a switch for the original zero-motion path.
2. **Encode the decision.** Carry the mode and vector through the coefficient queue. Extend [tile syntax](../rtl/av1_fixed_tile.sv), [entropy contexts](../rtl/av1_cdf_bank.sv) and [frame headers](B/encode.py) as needed. Start with LAST, identity GLOBALMV and NEWMV. Account for predictor selection, vector differences and symbol costs under [AV1 sections 5.11.23–24](https://aomediacodec.github.io/av1-spec/av1-spec.pdf). Choose motion when residual savings justify its bits.
3. **Close the reconstruction loop.** Use the same selected prediction for residual formation and inverse reconstruction. Store decoder-equivalent clipped samples. Limit motion to multiples of 16 luma pixels and disable in-loop filters to preserve constant chroma per block. Invalidate LAST on faults or size changes and request a key after detected receiver loss.

### Feasibility checks

The [standalone search study](C/motion/README.md) measured **16.33% lower pooled luma prediction error** over 751,680 blocks. Encoded quality, bitrate and timing gains remain open questions. Even one additional bit per visible block costs 48.6 kb/s at 480p30.

The [routed C design](C/results/implementation.csv) uses 149 of 208 EBRs and 5 of 7 LRAMs. Its 480p LAST occupies 487,424 bytes. The [estimated stripe cache](C/motion/stripe.csv) adds 91,392 bytes. Try 48 EBRs at 128 bits or two LRAMs at 64 bits. Both estimates exclude extra coding state and routing. Recheck timing before selecting a layout. C's current RAM banking does not support 540p.

## Follow-up experiments

After the matched comparison, test what each architecture can achieve independently. On LPDDR4, try a wider search or a second past reference, one at a time. On internal RAM, try tighter packing. Keep these gains separate from the cost of changing memory alone.

| Round | Experiment | Main question |
|---|---|---|
| 2 | Adaptive intra/inter selection | Can difficult blocks and scene cuts recover detail? |
| 3 | Neighbor motion-vector predictors | Can repeated motion cost fewer bits? |
| 4 | Skip and zero-residual coding | Can stationary areas release bits for moving objects? |
| 5 | Adaptive quantization | Can text, edges and small objects survive the rate cap? |
| 6 | Global camera translation | Can one shared motion estimate improve pans and flight footage? |
| 7 | Refresh and packet-loss recovery | How long does corruption persist after a missing packet? |
| 8 | Finer integer-pixel search | Do gains justify chroma interpolation and richer reference storage? |
| 9 | Compact references and revised banking | Can 540p30 outperform 480p30 within the same deadline? |
| 10 | Four-stream feasibility | Can the best design preserve independent pilot delivery with three other streams active? |

## Verification and handoff

- **Simulation.** Start with static scenes, known translations, partial edge blocks, cuts, resets, loss and stalls. Adapt the [requester tests](C/verify/README.md). Compare each reconstructed reference against uncropped dav1d and libaom decodes, including padding. Require identical packets with coding decisions fixed. In adaptive mode, memory stalls can alter rate feedback, so verify each run independently and report packet differences.
- **Implementation.** Compare LUT4, placed slices, registers, EBR, LRAM, DSPs and timing at all required corners. Include the LPDDR4 controller, PHY, queues and cache in the totals. Keep the 250 MHz DMA and 83⅓ MHz codec clocks. Follow the [board review procedure](review/README.md), record the tested image digest and verify restoration after the session.
- **Hardware.** Screen matched windows first. Run finalists over all 16 complete non-looping videos in `~/Videos/certuspro-suite/unique/` and separate live camera trials. Reuse the [scoring method](C/bench/evaluate.py). Report actual bitrate, output fps, rolling violations, p50/p95 latency, late and repeated frames, VMAF and SSIM before and after the 50 ms deadline. Hold the last available frame at missed deadlines. Include tracking, object recall and article OCR with sample counts.
- **Decision.** Report the resource and latency cost of LPDDR4 at equal codec settings, then the best achievable quality per architecture at matched bitrate. Prefer internal RAM when results are equivalent. Recommend LPDDR4 if it enables a useful gain in deadline-aware flight quality, resolution or capacity while preserving cadence and meeting the rate cap. Report regressions, CPU time per frame, PCIe traffic and recovery time. Separate modeled delivery, measured hardware service and live results.
- **Deliverables.** Leave reproducible scripts, a source and image manifest, per-scene CSVs, an executed notebook with live and replay examples, VMAF and SSIM radars, and an updated FPGA block diagram. Identify which variant to carry forward and what remains unverified.
