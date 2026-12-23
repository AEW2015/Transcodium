# Terra • LPDDR4 prediction trials

These are offline Transcodium H simulations. Only the controller-neutral screening model estimates second-reference choices. The coded trials use the H LPDDR4 AXI path. No physical measurements, synthesis, place-and-route, or FPGA scaling are implied. Host preparation supplies native 854×480 I420 at 30 Hz from the original benchmark sources. The same Sol detail filter runs after key selection. Scoring compares the visible crop at the common bicubic 1080p display size against untreated 1080p source frames. The original rolling-90 key policy and causal cut detector are fixed. All training pictures are within indices 0…89. Generated video, 17-beat LAST records and AV1 packets exist only in temporary directories during verification.

## What changed in actual bitstreams

[Flight summary](results/summary.csv) contains paired 0…29 tests from both flight clips. Each clip has equal weight. VMAF, NEG and float SSIM are scored at the 50 ms deadline. The AXI harness streams native LPC7 input directly into the real H ingress at the nominal 83⅓ MHz. It models a 3/4-rate word source with catch-up after backpressure and LPDDR4 transaction stalls. The service estimate adds 2.4 ms for transport and host work. Delivery uses a FIFO at 100 bytes/ms, including all OBUs and headers. This estimate omits capture, physical PCIe variability, radio framing and receiver costs. For CDEF it also omits filter time.

| Variant | Gain / motion cost / allocation | VMAF | NEG | SSIM | kb/s | Peak B | Largest 30-frame sum B |
|---|---|---:|---:|---:|---:|---:|---:|
| Original H9 | 5 / 0 / 0 | 12.950 | 11.221 | .76195 | 729.8 | 3,234 | 96,308 |
| Priced H9 | 5 / 4 / 0 | 13.540 | 11.662 | .76092 | 728.6 | 3,230 | 96,295 |
| Horizontal ±32 at y = 0, ±16 | 5 / 4 / 0 | 13.394 | 11.572 | .76347 | 727.9 | 3,230 | 96,148 |
| Combined H9 | 1 / 5 / 9 | 15.897 | 13.668 | .77001 | 727.1 | 3,249 | 96,524 |
| Horizontal ±4, ±8, ±12 conditional on equal chroma | 1 / 5 / 9 | 15.759 | 13.620 | .76900 | 726.4 | 3,249 | 96,464 |
| Horizontal ±4, ±8, ±12 with 2×8 chroma strips | 1 / 5 / 9 | 16.288 | 14.127 | .76804 | 727.0 | 3,249 | 96,485 |
| Horizontal ±2, ±4, ±8 with 1×8 chroma columns | 1 / 5 / 9 | 16.551 | 14.281 | .76979 | 726.9 | 3,249 | 96,485 |
| H9 + CDEF 4/1 | 1 / 5 / 9 | 16.160 | 14.038 | .77470 | 727.9 | 3,251 | 96,560 |
| H9 + CDEF 8/2 | 1 / 5 / 9 | 16.346 | 14.155 | .77717 | 726.3 | 3,251 | 96,590 |
| H9 + CDEF 12/4 | 1 / 5 / 9 | 16.556 | 14.405 | .77894 | 724.4 | 3,251 | 96,587 |
| H9 + CDEF 15/4 | 1 / 5 / 9 | 16.471 | 14.335 | .77882 | 724.3 | 3,251 | 96,577 |

The original H9 baseline spans 480 frames on all 16 clips. It averaged 15.932 VMAF, 12.670 NEG, .73702 SSIM and 720,013 bit/s with 3,260 bytes in its largest picture and 96,702 bytes in its largest one-second window. [Individual receipts](results/coded.csv) list each run, including PSNR by plane for the newer allocation-9 trials. None of the short runs above exceeded 3,333 bytes, 100,000 bytes per second or the idealized 50 ms deadline. This is limited prefix evidence. Each 30-picture scene supplies only one full bitrate window.

The 15-choice horizontal search always issues 240 columns per inter block, versus 144 in H9. The 172,032 additional column cycles amount to 2.064 ms if wholly serialized at 83⅓ MHz. In these traces source delivery and residual coding hide part of that work. The fine variants increased mean per-scene p95 modeled service from 15.015 to 15.648 ms. Both use exactly 15,232 prior AXI beats on each inter, 15,232 writes and 15,232 verification reads on every picture. The 32-byte beats give 1,462,272 bytes per inter, or 43.868 MB/s at 30 Hz. Keys omit prior reads. Each inter uses 1,008 prior bursts and 238 bursts in each of the write and verification phases. No reference leaves the encoder over PCIe.

The strongest horizontal option on these two prefixes improves 01 from 19.811 to 21.280 but changes 02 from 11.983 to 11.821. SSIM changes by −.00022 and mean U/V PSNR by about −.11 dB. Read [two-pixel staging and exact chroma](TWO.md) before using this option. The ±32 variant keeps all motion block-aligned, introduces horizontal class 5 for large predictor deltas, and needs one new binary CDF. Its worse encoded VMAF illustrates why the SAD screen alone is insufficient.

## Fixed-reconstruction screen

[Prediction data](results/prediction.csv) pools 463 inter pictures across 16 prefixes. For each proposed set, the C++ screen visits 16×16 patches in the H Morton order and compares conditioned native luma against prior padded H9 reconstructions. The last visible column of blocks contributes only six samples per row. The screen excludes padding-only blocks and references falling outside the visible image. Each prior reconstruction had to match both libaom and dav1d, including all padding and chroma. The H9 gate of four SAD units per visible sample reproduces the RTL count of moving blocks on every inter frame.

The separate `price64` screen minimizes SAD + 64 × estimated signaling bits. It uses zero for a collocated vector, one for a nonzero inherited vector, and two plus 12 per changed 16-pixel axis, scaled by the base-two log of the displacement. This simple sensitivity test predates choosing actual pressure-aware code 5. The RTL trials use Sol's actual selector. The screen keeps fixed H9 reconstructed history while testing alternative predictors. It excludes recursive drift, chroma costs and transform/entropy effects. Percentages are relative reductions in the pooled proxy, never encoded quality gains.

| Alternative | Flights | All 16 | Implementation cost |
|---|---:|---:|---|
| ±32 horizontal, y = 0 | 1.51% | 0.51% | 11 candidates on the same six-row stripe |
| ±32 horizontal, y = 0, ±16 | 2.17% | 0.75% | 15 candidates, no extra prior traffic |
| 5×5 aligned, ±32 | 2.93% | 1.14% | Eight rows, about 16 more EBRs and wider IDs |
| 5×5 step 8, ±16 | 3.62% | 1.74% | Cross-block luma and chroma, 25 candidates |
| 9×9 step 4, ±16 | 5.90% | 3.76% | 81 candidates, 27.9 ms of serial column reads alone |
| 17×17 step 2, ±16 | 7.32% | 5.12% | 289 candidates, 99.4 ms of serial column reads alone |

A full 2-D fine search needs a different chroma layout. Restricting the extra vectors to the horizontal direction lets eight exact chroma columns per plane fit the existing 16-byte metadata beat. A full 8×8 chroma predictor per plane would raise traffic to 61.93 MB/s on all-inter 480p30 including write verification.

## One more past picture

[Reference sensitivity](results/reference.csv) tests t−2 and the last decoded key independently, both invalidated by a new key. Collocated, full nine and selective nine are separate alternatives. Selective mode opens the older search only when the best of the nine LAST choices has mean absolute error of at least 16. The older prediction won on 20.31% of such difficult flight blocks and 14.55% across the suite for t−2. There is no lookahead. Separate spatial histories approximate the per-reference predictor.

The first price assumes one index bit on every visible block when the older picture exists, plus two units on older choices. At that price, selective t−2 saved 0.14% of the flight proxy and lost 0.16% on the suite. Repricing the *same decisions* with the empirical binary entropy of the 1,792 coded reference indices gives +1.49% and +0.99%. With free indices this ceiling is +2.07% and +1.44% for those decisions. Empirical entropy is a diagnostic, never used in selecting vectors. Actual AV1 index CDF costs, different predictor contexts and coding drift could move the result either way.

Current H always refreshes LAST in slot 0. Two physical slots alternate because a picture cannot be overwritten before successful verified commit. Keeping an older frame needs at least three physical slots, synchronized AV1 reference slot assignment, reference-index contexts, revision of spatial candidates, and a third generation of pair-integrity checks. A complete additional 480p prior read adds 487,424 bytes per eligible inter, up to 58.49 MB/s gross traffic. Another full six-row stripe would consume about 48 EBRs. Selective on-demand reads of row-order pairs have less locality and would require a new controller schedule. The CSV shows pair-granular lower and upper distinct-read bounds, assuming perfect reuse. The cost sensitivity and modest gains do not justify replacing the working reference protocol yet.

## Directional filter scope

`directional.py` sets enable_cdef and inserts the 16-bit, single-preset, damping-5 syntax before tx_mode. Chroma filtering stays disabled. `cdef.hpp` calculates each unskipped 8×8 block's directional scores, variance adjustment, constrained primary/secondary taps and clipping. It uses the actual RTL skip map and the complete padded picture. On the next inter, the simulation compares every raw AXI return against the earlier write and supplies the corresponding filtered beat to the motion cache. This affects search, prediction and residuals. It is a software model inside the prediction loop, with no decoder feedback. The existing hardware rolling check still covers unfiltered writes. A separate software record check and direct comparison verify every filtered byte against both independent decoders.

Preset 12/4 improved the two-flight mean by 0.660 VMAF, 0.736 NEG and .00893 SSIM. On 01 it lost .171 VMAF. On 02 it gained 1.491. Its timing estimate excludes the actual filter and any new buffering. Controller integration must cover two-pixel borders, true skip metadata, integrity checks on the correct data, prefetch stalls and reset invalidation. A receiver-only filter or a header-only change would leave the encoder predicting from the wrong picture.

## Reproduction

Run in this directory with the local offline Verilator image, original suite and existing immutable project dependencies. `experiment.py` is the current harness. `run.py` is the original short-screen runner. Existing results with a matching binary and trace are reused. Use an empty private results directory for a new run.

```bash
py=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
bash build-model.sh
"$py" -B experiment.py base --scene {01..16} -j2
for mode in mix priced15 mixfine mixstrips mixtwo mixcdef; do bash build-h.sh "$mode"; done
for mode in mix priced15; do "$py" -B experiment.py "$mode" --cost 4 -j2; done
for mode in mix mixfine mixstrips mixtwo; do
  "$py" -B experiment.py "$mode" --gain 1 --cost 5 --aq 9 -j2
done
for preset in 17 34 51 63; do
  "$py" -B experiment.py mixcdef --gain 1 --cost 5 --aq 9 --preset "$preset" -j2
done
python3 -B summarize.py
bash aq.sh
```

The original baseline binary is `duel/terra/fast/build/obj/Vfast`. Frozen combined candidates use `next/cad/H/mix/candidate.json` to verify every included RTL source before the private overlay. `build/*/inputs.sha256` records the exact final testbench and RTL files, and each result records the binary, native-input, conditioned-input, trace, OBU, decoded and LAST digests. The original solver trials in this folder are independent of hardware holdout captures.

## Follow-up selection

The strongest **synthesis candidate** is the [two-pixel horizontal option](TWO.md), including its paired 90-frame tests at allocation 15 and additional 14-scene screen. Its 22 codec-side RTL files all matched the staged fine candidate hashes. Gains were small relative to plausible timing variation, and the color metrics warrant a physical check. The [standalone CDEF kernel](kernel/README.md) also passed image and stall tests. Its full-picture scheduling remains the main integration challenge. [Filter-latency sensitivity](results/cdef-latency.csv) indicates that serial filtering would miss many deadlines.

Compiler objects, staged copies, temporary calibration media and binaries from this work were removed after verification. The SHA-256 manifests in `build/*` preserve the original identity of each test. Rebuilding uses only the source scripts and the immutable dependencies described above. The paired 90-picture and suite checks read existing receipts with `python3 -B aq.py`, `python3 -B timing.py` and `python3 -B suite.py`. No Verilator build is required to reaggregate the tables.
