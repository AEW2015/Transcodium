# Astra's shared rate and detail experiments

These are direct Verilator simulations of the F image’s encoder core at 854 × 480, 30 fps, Q160. The same synthesizable changes stage against H. Results here do not include PCIe service, LPDDR4, radio or display timing. Physical results belong to the bench campaign. All samples are training prefixes at indices 0 through 89 at most, prepared from the 1080p references with the existing host Lanczos conversion. The FPGA receives native 480p. Sol's fixed native input policy and motion code 5 are held constant. The reference is always the unmodified source.

## Initial findings

Of the twelve distinct runtime settings in the paired 90-frame test, **mode 9** scored best among those that improved all three metrics. Compared with the unchanged core, VMAF rose by 1.962, NEG by 1.565 and SSIM by 0.00242. **Mode 15** had the highest VMAF and NEG gains of 4.146 and 3.355 respectively. SSIM fell by 0.01119. The center budget improved center detail at some cost to the visible border in the regional screen. The windows overlap the original filter training data. Use hardware and reserved time periods before drawing a piloting conclusion.

All 2,160 runtime pictures and all 1,464 rolling 30-frame windows met their respective byte thresholds in the two-flight screen. Each of the twelve settings ran once per clip. Selector values 4, 5, 12 and 13 duplicate values 0, 1, 8 and 9. Unchanged-core controls and other experiments are separate.

## What changed

The originals in F/build/map/inputs and H/build/map6/inputs share the same last_stream, last_worker, fpv_last and quant_lane. Only the existing ingress adapter differs in this path. Stage a **private copy** with the Sol overlay first if applicable, then call the following from fpv800.

    python3 -B next/astra/overlay.py <private-rtl-directory> runtime

The four runtime bits are independent of the motion code. They apply to the whole picture. Frame ID bits 43 through 40 carry the unsigned sum of these flags.

| Value | Operation |
|---:|---|
| 0 | Existing controller. Full 90-frame packet hashes, decoded hashes, write-check hashes, cycles and quality samples must match the unchanged Verilator core. |
| 1 | Raise the post-quantized inter luma DC suppression threshold by one level. Preserve key DC, chroma and terminal suppression. |
| 2 | Give coherent native edges one step less suppression and flat luma blocks one additional step. |
| 4 | With flag 2, allow up to two steps of relief on coherent edges. No effect by itself. |
| 8 | Increase target increments in the middle 10 × 4 superblocks and reduce them outside. Applies at the nominal 480p30 Q12 step. |

**Center allocation.** The padded raster is 896 × 512 with 1,792 blocks. Middle blocks use a Q12 increment of 9,216, or 2.25 bytes per block. Other blocks use 6,023, about 1.47 bytes. The sum changes by 0.15625 bytes over a frame, from 3,133.8125 to 3,133.96875. The separate cutoff stays at 3,269 tile bytes, and entropy latency and OBU headers still matter. These increments move the cumulative target during coding. They are not fixed per-region byte assignments.

**Coherence.** The worker samples four source luma pixels per row, x = 1, 5, 10 and 14. Signed left/right and top/bottom contrasts each use 32 samples per side. A mean difference of at least 24 levels in either direction qualifies as coherent. Both contrasts must be below six levels to qualify as flat. The sums reset at row zero. Only accepted rows count. The classification is registered before the transform row pass. It needs no frame history or additional RAM. Raising the floor can cause an all-zero block, leaving the existing skip syntax and reconstructed LAST path responsible for consistency.

**Static timing fallback.** In place of the runtime overlay, use the following for mode 9 without the classifier or runtime control bus. Fixed8 omits the DC change as well. Both scripts expect a fresh private copy, never a previously modified worker.

    python3 -B next/astra/fallback.py next/cad/<architecture>/<private-copy>/rtl fixed9

**Pending entropy trial.** The coefficient FIFO owns two blocks. A successful next dispatch implies at most one previous queued block. The estimator counts emitted nonzero coefficients, reserves one byte each plus an initial byte for a nonempty block and two for a nonzero inter vector, and releases the estimate as the newest block drains or retires. Output bytes stay in the actual count. On the paired first 30 frames this reduced standard VMAF by 0.126 and NEG by 0.035 while gaining 0.00083 SSIM. The runtime overlay excludes this estimator. Accurate per-token cost and entropy-state predictions remain untested.

## Independent 16-clip screen

The first 30 pictures from each scene were sampled at fixed gain 5 with the original nine-position selector. At the midpoint, tracks had to survive a ten-step path. These short samples and the 90-frame training prefixes overlap, so their counts should never be added as independent evidence.

| Setting | Δ VMAF | Δ NEG | Δ SSIM | Center Y Δ dB | Border Y Δ dB | UV Δ dB | Matched tracks / 2,479 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0 | 0 | 0 | 0 | 0 | 0 | 129 |
| 8 | +0.876 | +0.723 | +.00085 | +.153 | −.134 | +.020 | 117 |
| 9 | +1.286 | +1.008 | +.00406 | +.171 | −.113 | +.079 | 126 |
| 11 | +1.887 | +1.620 | −.00319 | +.144 | −.129 | −.089 | 117 |
| 14 | +1.615 | +1.485 | −.01249 | +.074 | −.195 | −.360 | 112 |
| 15 | +2.087 | +1.800 | −.00947 | +.084 | −.169 | −.309 | 120 |

[Mode 9](region/all16.csv) is the balanced setting when SSIM and chroma count. It preserved three fewer source tracks than bypass. [Mode 15](region/all16.csv) improved VMAF on 15 of 16, and SSIM on only one. Score these settings again with the priced motion search. These results isolate the rate and retention changes alone.

## Supplemental rate experiment

[Gate 15](results/gate.csv) is a separate simulator-only variant of mode 15. It raises suppression on flat blocks only when the feedback level is at least two. Over the paired 90-picture prefixes it used 730.05 kb/s, lifting SSIM by 0.00838 over normal mode 15 at the expense of 1.083 VMAF and 0.916 NEG. Against the original core, the gains were still +3.063 VMAF and +2.439 NEG with a 0.00281 SSIM reduction. The gate is excluded from the synthesis overlay. A fair next trial would combine this single modification with priced motion and measure the delivery budget.

## Measurement files

- results/screen.csv isolates the first 30-frame trials on Bando and Freestyle Peak. “stripe” transfers most of the nominal slope from padded-only to visible blocks. “center” is runtime 8. “ramp” raises every slope. “mid” reduces the mid-band luma AC threshold. “dc” and “skipdc” increase inter luma DC floors by one and two levels. “edge” and “strong” correspond to runtime 2 and 6.
- results/runtime.csv compares 90-picture training prefixes. Each pair has 122 complete 30-picture rolling windows. The base is the unchanged core. Columns prefixed d_ show differences from that control.
- region/flight.csv, region/others.csv and region/all16.csv compare the two flight clips, 14 other videos and all 16, respectively, on indices 0 through 29. Each clip has one complete one-second window. This short screen cannot establish full-clip compliance.
- Per-setting JSON rows store frame index, key flag, complete AV1 bytes, simulation cycles, first-byte cycle, VMAF, VMAF NEG and float SSIM. The first-byte cycle is the encoder core's event, not receipt of a completed host packet.
- All means weight clips equally. VMAF v0.6.1, its NEG companion and float SSIM use the full-resolution source against cropped bicubic-upscaled decoder output. PSNR in dB compares decoded native samples to original native inputs, with a peak of 255. Center means x = 128..767 and y = 128..383. Border means all remaining visible pixels. UV pools chroma errors from both planes. Tracks use source features on ticks 15..25 with the original 1080p benchmark routine, one window per scene.

Both libaom and dav1d decode each packet train. F's verifier compares the uncropped decoded frame hashes and checks every reconstructed padded LAST record against the simulator's 128-bit rolling check. Temporary packets and score logs are discarded after each probe. No recordings, bitstreams or reconstructed pictures are retained in these results.

## Reproduction

The existing local container builds only the isolated Verilator test design. The unchanged direct core and source snapshots are read from duel/sol. Use the bench Python environment with ffmpeg, libvmaf and OpenCV. All commands below run from fpv800/next/astra. Completed JSON files are cached by setting, scene, prefix length and binary hash. Compare in a clean private workspace after changing any benchmark code.

    export PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
    export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
    bash build.sh sweep
    bash build.sh runtime
    bash build.sh fixed9
    bash build.sh gate
    "$PY" -B trial.py base -n 90 -j 2
    "$PY" -B trial.py bypass pending edge dc stripe ramp center strong mid skipdc -n 30 -j 2
    "$PY" -B trial.py rt0 rt8 rt2 rt6 rt9 rt10 rt14 rt3 rt15 rt11 rt1 rt7 -n 90 -j 2 --binary runtime
    "$PY" -B trial.py fixed9 -n 5 -j 2 --binary fixed9
    "$PY" -B trial.py gate15 -n 90 -j 2 --binary gate
    "$PY" -B report.py
    bash region.sh rt0 rt9 rt14 rt8 rt15 rt11
    python3 -B compact.py
    python3 -B audit.py
