# AV2 Pilot on SCU200 • Quantization, bitrate and latency

17 December 2026 · SCU200 Rev B · 1080p30 · SCU200-AV1-AV2-drone

[Per-scene measurements](summary.csv) · [Per-picture measurements](frames.csv) · [Hardware data and models](screen.csv) · [Reproduce the study](REPRODUCE.md)

**Keep Pilot at Q128 for now.** Increasing chroma to Q152 saved 1.01% on the excerpts while color error increased 28%. Independent access to input data gave AV2 the largest latency improvement in simulation. For bitrate, prioritize expensive inter pictures and bursts of large keyframes. This study left the board untouched.

## What the board already did

The earlier Drone 3 hardware replay returned 8,703 matched pictures per codec from four complete flights, with zero drops and one late interval on the first pass. The repeat of that flight had no late starts. LPDDR5 supplied test video. The prediction stores stayed on chip. Mean VMAF uses v0.6.1. Peaks cover 30 consecutive native packets within a flight.

| Hardware at 29.993 fps | Mean Mb/s | Peak Mb/s | VMAF | Median first byte | P95 last byte |
|---|---:|---:|---:|---:|---:|
| AV1 Event | 15.27 | 35.38 | 85.41 | 0.229 ms | 21.148 ms |
| AV2 Pilot | 11.38 | 30.70 | 78.14 | 0.229 ms | 20.596 ms |

AV2 used 25.43% fewer bits and scored 7.27 points lower. This comparison uses different operating points. It cannot establish an equal-quality compression advantage. No complete flight reached the original mean VMAF goal above 90. The two cores finished within a similar interval because either one can stall their shared input. On 8,479 pictures AV1 finished later. The two last-byte times had a correlation of 0.9984.

The existing routed SCU200 diagnostic used 41,315 LUTs, 157.5 of 192 BRAM36 equivalents, no UltraRAM and 137 DSPs. The AV2 hierarchy used 6,593 LUTs, 75 BRAM36 equivalents and 54 DSPs. Setup slack was +0.225 ns at the design clocks. Those figures apply only to Drone 3. The proposed variants need fresh routing, including a separate SU45P build.

## What the quantizer changes

Both key and inter pictures in Pilot use base Q128 with adaptive coefficient coding. AV1 Event uses Q80. The two indices belong to different codec scales. The difference between 80 and 128 does not express a quality or bitrate ratio.

AV2 Pilot already accepts eight-bit 4:2:0. For each 16×16 luma region, it keeps one mean for the 8×8 Cb block and one for Cr. It sends their predicted DC residuals and no chroma AC coefficients. Inter residuals at most 3 sample units are suppressed, rising to 6 under pressure. Pilot retains DC and up to 35 AC positions for luma, suppresses magnitude-one key coefficients above position 10, and applies a fine-domain cutoff of 3 to inter AC differences. Key and inter coding therefore behave differently even at the same base index.

The [AV2 v1.0.0 specification](https://av2.aomedia.org/v1.0.0/index.html) in §§5.4.8, 5.18.6 and 7.14.2 and the [AVM quantizer table](https://raw.githubusercontent.com/AOMediaCodec/avm/v1.0.0/av2/common/quant_common.c) allow a shared chroma offset while holding the base fixed. The tested reconstruction steps are 196 at Q128, 248 at Q136 and 392 at Q152 in this RTL's units. One step changes the predicted chroma mean by approximately 3.06, 3.88 or 6.13 sample units before rounding. Raising the index by 24 doubles the step. All streams remain eight-bit.

For +8 the sequence signals the maximum positive base offset. For +24 a signed frame offset adds one byte to every native packet. The chroma prediction loop uses the new inverse step for both key neighbors and stored anchors. Changing the header alone would leave inconsistent predictors. All coding ran in the simulated RTL. Host work was limited to framing and subsequent verification or display.

## New matched RTL experiments

Six excerpts × eight consecutive pictures × nine encoded variants gave 432 decoded pictures in 54 AV2 IVF files. Every excerpt began after reset. The baseline contained 32 keys and 16 inters. The two Rockies excerpts were all keys. All variants kept the same key schedule in this test. The extra restored display row reuses the half-saturation packets. Rates include codec headers at 30 fps and exclude IVF and diagnostic overhead. Positive savings mean fewer bits. The two VMAF models have distinct scales.

| Treatment | Mb/s | Saved | VMAF v0 | VMAF v1 | UV RMSE ↓ | Strong color RMSE ↓ |
|---|---:|---:|---:|---:|---:|---:|
| Pilot Q128 | 15.515 | — | 79.10 | 70.08 | 1.89 | 2.72 |
| Chroma Q136 | 15.508 | 0.04% | 79.10 | 70.69 | 2.00 | 2.77 |
| Chroma Q152 | 15.358 | 1.01% | 79.10 | 67.11 | 2.42 | 3.25 |
| Q152 plus extra inter luma | 15.426 | 0.57% | 79.43 | 67.21 | 2.42 | 3.25 |
| Trim luma | 14.833 | 4.39% | 76.86 | 69.04 | 1.89 | 2.72 |
| Retain more luma | 15.857 | −2.21% | 80.07 | 70.46 | 1.89 | 2.72 |
| Suppress small muted DC residuals | 15.376 | 0.89% | 79.10 | 66.27 | 2.46 | 2.77 |
| Half saturation | 15.364 | 0.97% | 79.10 | 57.10 | 5.43 | 13.79 |
| Half, then restore at display | 15.364 | 0.97% | 79.10 | 67.68 | 2.35 | 2.99 |
| Neutral gray in 4:2:0 | 15.161 | 2.28% | 79.10 | 71.71 | 10.38 | 27.07 |

**Most of the Q152 saving came from keys.** Keys saved 30,506 of the 31,233 bytes. Inter pictures saved 727 bytes in total. Ten of the 48 packets grew. The largest packet shrank from 130,146 to 129,408 bytes. Savings ranged from 0.55% on fast Rockies to 3.26% on slow coast, with 1.16% on freestyle. Mean time to the last byte fell by only 0.006 ms. These excerpts cannot establish a reduction in full-flight one-second peaks.

**Luma is a stronger control with a measurable cost.** The trim experiment moved the key unit-level cutoff from position 10 to 6 and increased the inter dead zone from 3 to 4 after position 6. Both VMAF models fell on every frame. The detail experiment extended the key cutoff to 12 and lowered the first five inter cutoffs to 2. Both models improved on every frame. The combined variant kept Pilot key luma and used the smaller inter cutoff with chroma Q152. It improved v0 on all 16 inters. Its largest freestyle packet grew from 89,896 to 90,158 bytes. The small mean gain conceals both burst and color costs.

**Color needs a separate check.** UV RMSE pools squared errors across both visible 8-bit color planes against the unmodified source. Strong samples have either component more than 24 levels from 128. Slow coast supplied 82.6% of those samples, so this subset has limited diversity. Muted-block suppression requires both block means in 104–152 and discards per-channel errors up to 3 on keys or 7 on inters. Half saturation uses 64 + floor(C/2). A cooperating display applies clip(2C − 128, 0, 255). A generic decoder displays muted color. Neutral gray preserves color syntax, so it does not measure the cost of a true monochrome bitstream.

All pure chroma treatments retained identical decoded luma hashes for every picture. [Netflix explains why VMAF v0 misses color artifacts](https://netflixtechblog.com/vmaf-v1-good-is-not-good-enough-60d7e4244ea8). The [v1 model](https://github.com/Netflix/vmaf/blob/master/resource/doc/models_v1.md) includes chroma features, yet gray scored higher here despite 5.5 times the UV error. A [human visual search study by Nuthmann and Malcolm](https://www.pure.ed.ac.uk/ws/portalfiles/portal/25143656/final_published_open_access_pdf_eye_guidance.pdf) found that color aided locating and verifying targets. It provides no safe threshold for FPV pilots. Test colored gates, small flags, thin features and similar-brightness obstacles in recorded playback with randomized conditions. Measure misses and response time alongside quality. Retain the color default until those comparisons exist.

## Latency experiment and limits

In five earlier 30-picture paired simulations, AV1 stalled the source in 104 pictures and AV2 in zero. In the new experiment a one-byte end marker replaced AV1 in the shared diagnostic transport. The same simulated AXI reader, raw checks and AV2 engine remained. The control used both real codecs. AV2 reproduced all 48 baseline packets byte for byte.

| First accepted planar word to AV2 event | Paired control | AV2 alone |
|---|---:|---:|
| Mean first entropy byte | 0.410 ms | 0.410 ms |
| Mean last entropy byte | 19.545 ms | 16.051 ms |
| P95 last entropy byte | 28.106 ms | 16.385 ms |
| Fast Rockies mean last byte | 27.876 ms | 16.357 ms |
| Slow coast mean last byte | 15.873 ms | 15.873 ms |

Removing the shared stall reduced mean last-byte time by 3.49 ms, or 17.88%. The simulator skips idle blanking. The [Drone 3 hardware](../../DRONE3.md) ran both cores with the shared input handshake. These intervals exclude exposure, prefetch before the first planar word, complete-result buffering, PCIe, radio, software decode and display. Hardware median submission-to-paired-result was 58.354 ms and already includes overlapping FPGA work. Do not sum these intervals.

## Ten prototypes in priority order

The first four have the best evidence for the current goals. Costs are engineering estimates relative to the current core. The links describe precedents. No published savings were applied to this RTL.

| Rank | Change to test | Why and how to evaluate | Hardware cost and main risk |
|---:|---|---|---|
| 1 | Give AV2 an independent input reader | Split the ready handshake in stream_pair.sv. Use two cursors on each immutable LPDDR5 playback slot and release it after both finish. Compare both packet hashes and last-byte P95. [FPGA pipeline study](https://www.mdpi.com/2227-7080/13/10/433) | Medium. Extra AXI arbitration and buffering. For J31, measure skew before sizing a bounded FIFO. Keep references on chip. |
| 2 | Predict when inter will cost more than a key | Test recent key/inter costs and first-strip prediction error before committing syntax. Add cooldown and preserve mandatory recovery keys. [AV1 conditional mode selection](https://arxiv.org/abs/1908.11166) | Low to medium. A bad decision changes future anchors. Log the next full GOP and quality. |
| 3 | Track real output bytes against a link budget | Count accepted native bytes and framing separately from the current frozen-CDF size estimate. Start with a shadow leaky bucket in av2_stream.sv beside the 29-frame history. [Meta RTC rate control](https://engineering.fb.com/2026/06/22/video-engineering/adopting-av1-for-real-time-communication-rtc-meta/) | Low. Avoid oscillation and quality pumping. Measure queue delay as well as mean rate. |
| 4 | Protect the link during oversized keys | Adjust high-frequency retention gradually by completed row and bytes remaining. Keep DC and low frequencies stable. The existing thin-key cutoff above 12 adds little with Pilot already pruning above 10. [AV2 coefficient coding](https://arxiv.org/html/2601.02712v1) | Low to medium. Protect reconstructed anchors, avoid horizontal quality bands and never truncate entropy output. |
| 5 | Give AV2 an early transport path | Test an initial 16 or 32-byte record and timeout, then normal bursts. Carry frame ID, offset, final length and abort status. [AMD low-latency VCU design](https://docs.amd.com/r/en-US/ug1449-multimedia/Low-Latency-and-AMD-Low-Latency) and [Vidaptive](https://people.csail.mit.edu/pkarimib/papers/Vidaptive.pdf) | Medium. A shorter internal record alone cannot bypass whole-result DMA. Reassemble complete legal OBUs or emit independently framed legal groups. |
| 6 | Force a split on the first inter superblock only | An empty prefix can wait for 16 records in av2_superblock.sv. Test early syntax with a fixed first split. Compare first-byte P95, added symbols and decoded pixels. [AV2 syntax](https://av2.aomedia.org/v1.0.0/index.html) | Low to medium. Update contexts consistently. Smaller time to entropy may leave time to display unchanged. |
| 7 | Choose trailing coefficients by estimated bit cost | Compare keeping, decrementing or zeroing the last few AC levels with a small rate and distortion table. Test against the measured trim/detail tradeoff. [AV2 transform and entropy methods](https://arxiv.org/abs/2601.02712) | Medium. Include end-of-block cost and reconstruct every chosen anchor. Check timing around the symbol path. |
| 8 | Try coarse translation for flying shots | Estimate a frame or strip offset from sparse luma differences. Start with zero and adjacent 16-pixel offsets. Include motion-vector bits in each decision. [AV2 overview](https://norkin.org/research/av2_overview/) | High. The sequential exception store needs indexing, legal MV syntax and border handling. Check fast turns separately. |
| 9 | Spend fewer color bits only where visual cues are weak | Test Q152 only during pressure or use muted-block suppression with a local chroma range guard for small saturated objects. Compare against Q136 and the combined variant. [Cross-channel quantization research](https://arxiv.org/abs/1612.07893) | Low for a frame offset, medium for local activity. A small colored object can disappear in a block average. |
| 10 | Remap chroma for a controlled receiver | Test a gentler curve around neutral with preserved saturated endpoints. Compare to the measured half-gain and inverse pair. [VMAF chroma limitations](https://netflixtechblog.com/vmaf-v1-good-is-not-good-enough-60d7e4244ea8) | Low arithmetic cost, extra receiver dependency. Check clipping, generic client fallback and task performance. |

## Why target inter selection and large keys separately

**Retrospective screen.** Before a proposed inter following key, inter, key, flag the previous inter if its tile was at least 48 KiB and over 1.25 times the preceding key. The test flagged 971 pictures and caught 810 of 874 instances where AV2 exceeded AV1. Among 967 flagged positions coded as keys in Drone 2, the observed byte difference amounts to 0.469 Mb/s over all flights. Thresholds were explored on these same clips. The older build used different settings and reference histories. This is a lead for testing, never a projected saving.

**Illustrative link model.** At an assumed 25 Mb/s payload rate and 30 fps the link services 104,167 bytes per picture on average. Start empty on each flight, enqueue one complete packet per tick and drain at a constant rate. On Rockies, even an 18.35 Mb/s mean allowed a maximum 961 ms pre-service wait. A separate ideal controller would have to remove 2.90 MB across 200 keyframes to keep the next wait within one frame. That is 1.22% of Rockies bytes but 12.21% of the affected packets. This is a re-encoding target. Real radio overhead, loss, retransmission and streaming during encoding are outside this model.

**Transport.** The 150 paired RTL pictures showed a median of 0.718 ms and P95 of 4.858 ms between first AV2 entropy and first internal payload. The current result-slot design still waits for completion. Annex B length fields must describe the final payload. Measure first usable host bytes, decoder start and display separately before claiming end-to-end gains.

## Verification and next decision

The normalized inputs start at zero-based frames 748 for freestyle, 90 for Calvillo, 975 and 2685 for fast and slow coast, and 1470 and 1200 for fast and slow Rockies. Verilator modeled the 187.5 MHz pipeline. The unmodified [AVM v1.0.0 decoder](https://github.com/AOMediaCodec/avm/tree/v1.0.0) decoded all streams. The second pass checked decoded hashes. A separate DC reconstruction check matched all 149,299,200 visible color samples across the two offset experiments and the combined variant. VMAF v1 used v1.0.16_3d0h with both inputs converted to 10-bit for scoring only.

Run the next candidate with both real cores through the full four clips and held-out footage with rapid roll, low light and small colored cues. Hold AV1 bit exact. Require zero missing pictures and correct decoder recovery. Compare native average, largest packet, rolling second, P95 latency, both VMAF scores and color error per flight. Sweep at least four operating points with overlapping quality before reporting an equal-quality rate advantage. Evaluate the original above-90 goal separately. None of these short tests establishes flight suitability or hardware signoff.
