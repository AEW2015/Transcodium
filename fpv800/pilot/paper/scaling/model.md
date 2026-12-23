# What 784 kb/s buys at 30 fps

**480p30 is the largest of these five sizes that can sustain the reference density on the stated link.** At 540p30 the same AV1 bits per visible pixel would need about 991 kb/s of payload. A single nominal packet takes 42.2 ms at 784 kb/s, which fits inside 50 ms in isolation. The sender makes one every 33⅓ ms. A queue must grow unless the encoder spends fewer bits, the link gets faster, or the source cadence falls.

[Publication figure](scaling.pdf) · [Density scenarios](density.csv) · [35 rate and size combinations](grid.csv) · [Memory arithmetic](memory.csv) · [Source hashes](inputs.csv)

## Nominal scaling

All inputs are native 8-bit I420 at the stated geometry. The host prepares them before the FPGA. No FPGA scaling enters these scenarios. Assume a decimal 800 kb/s link with 2% reserved for other traffic, leaving **784 kb/s or 98,000 bytes/s** for the AV1 stream including headers. The reservation is a design assumption. All rates use decimal prefixes, with binary KiB and MiB for storage.

The baseline density is 784,000 / (30 × 854 × 480) = **0.0637523 bit per visible luma pixel**. The numerator includes chroma and syntax. For visible area P, the payload target is 784 × P / 409,920 kb/s. Dividing by 0.98 gives the corresponding gross link target. An alternative assigns identical bits to every coded 16 × 16 block, including the padded edge. The baseline has 1,792 blocks. This second case scales the 784 kb/s payload by block count divided by 1,792.

| Native input | Fixed 784 kb/s bits/pixel | Equal visible density, net kb/s | Gross kb/s | Equal block density, net kb/s | Wire ms at fixed 784 | Sustainable fps at visible density |
|---|---:|---:|---:|---:|---:|---:|
| 640 × 360 | 0.11343 | 441 | 450 | 420 | 18.7 | 53.4 |
| 854 × 480 | 0.06375 | 784 | 800 | 784 | 33.3 | 30.0 |
| 960 × 540 | 0.05041 | 991 | 1,012 | 945 | 42.2 | 23.7 |
| 1280 × 720 | 0.02836 | 1,763 | 1,799 | 1,680 | 74.9 | 13.3 |
| 1920 × 1080 | 0.01260 | 3,966 | 4,047 | 3,570 | 168.6 | 5.9 |

The last two columns use equal *visible* density. The frame rates are transport limits only. Each model assumes the entire budget can be filled. The pilot's actual tile threshold is 3,186 bytes, with a nominal 64-byte allowance giving a 3,250-byte packet target, or 780 kb/s at 30 fps. Such a packet takes 33.16 ms at 784 kb/s and 32.50 ms at 800 kb/s. Feedback delay and AV1 headers can move the actual size. The operative tests count every packet and each second of admissions.

**Equal density does not imply equal quality.** Resolution changes resampling losses, motion relative to block size and the number of edges that need coding. Padding costs much less than equally textured detail in this encoder. Both density rules are engineering scenarios. Neither is an error bound or a fitted VMAF model.

## Timing sensitivity using measured lengths

[Wire replay](wire-replay.csv) starts with the 14,850 actual packet sizes from the revised on-chip F image on all 16 files, `pilot/results/radioF_sessions.csv`. It verifies each small `stream.csv` against the receipt and checks the total against `radioF_summary.csv`. The baseline payload averaged **728.725 kb/s**, below the nominal capacity. This is a single fixed baseline to preserve the same pattern of bursts across all scenarios.

For a thought experiment at each new size, round each entire packet up to the next byte after multiplying by the visible area ratio. The model scales headers with payload and assumes coding decisions and relative burst sizes are unchanged. For source tick i with arrival at 1,000 × i / 30 ms and scaled length B, link completion is the later of the arrival or prior completion plus 8B / link_kbps ms. Reset the FIFO at each clip. This ideal replay omits encoder service, host pacing, the rolling admission gate, losses, decoder cost and display. It tests only the link requirement. No new AV1 stream was generated.

* At 480p the original sizes give 32.82 ms p95 serialization and no queue at ideal 30 Hz arrivals.
* At 540p the rescaled pattern averages 921.69 kb/s. At a fixed 784 kb/s, 14,363 of 14,850 simulated arrivals miss 50 ms. A finite queue with dropping or feedback would behave differently.
* Scaling the link with visible area keeps the modeled p95 close to 32.82 ms at every size. Encoder work still increases. Even ideal serialization consumes about two thirds of a 50 ms deadline at full utilization.

## Reference storage, cache and traffic

The hardware stores one 272-byte record per coded 16 × 16 block. Round each dimension up to a multiple of 64 for coded padding. There are 16 blocks per 64 × 64 superblock. Each record contains 256 luma bytes in column order, two constant chroma values and 14 zero bytes. A detailed image and a flat image occupy the same space. The check in `review/last.py` verifies constant decoded chroma within each 8 × 8 block.

Let M = 272 × block_count. The F design replaces one LAST reference in place after the search cache has protected old data. H writes the alternate LPDDR4 region, reads it back and commits only after verification. Two active regions occupy 2M bytes inside two reserved 4 MiB slots at 16 and 20 MiB. Only the relevant prefix of each slot is transferred. Host PCIe traffic carries no reference bytes.

| Input | Padded | Records | One LAST, bytes | Six-row cache, bytes | F inter read + write, MB/s | H inter AXI, MB/s | K observed payload per source second, MB/s |
|---|---|---:|---:|---:|---:|---:|---:|
| 360p | 640 × 384 | 960 | 261,120 | 65,280 | 15.67 | 23.50 | 23.24 |
| 480p | 896 × 512 | 1,792 | 487,424 | 91,392 | 29.25 | 43.87 | 43.38 |
| 540p | 960 × 576 | 2,160 | 587,520 | 97,920 | 35.25 | 52.88 | 52.29 |
| 720p | 1280 × 768 | 3,840 | 1,044,480 | 130,560 | 62.67 | 94.00 | 92.96 |
| 1080p | 1920 × 1088 | 8,160 | 2,219,520 | 195,840 | 133.17 | 199.76 | 197.54 |

F and H columns are arithmetic under continuous inter coding, excluding local search traffic. The earlier K hardware column uses one key and 29 inter pictures per second, verified against actual counters. All three columns use the **30 fps source timeline**. Actual bus usage and peak throughput depend on timing and protocol overhead. The 11-position F/H image addresses 360p and 480p. Its higher-size entries describe proposed geometry extensions.

* With n pictures and k keys, logical reference traffic is M × (2n − k). H adds nM bytes for readback, totaling M × (3n − k). At 480p the matched H runs both transferred 43.489 MB/s for 14 keys in 540 pictures despite different output rates. The script checks each of the 144 K file sessions in the three reported cohorts against the prior, write and verification counters in `E/results/memory.csv`.
* The 256-bit AXI interface carries two records in 17 beats. Its ideal read direction at 83⅓ MHz could carry 2.667 GB/s. The 1080p continuous inter read demand, prior plus verification, would be 133.17 MB/s or 4.99% of that arithmetic ceiling. The writes add 66.59 MB/s. Bus turnarounds, burst setup, refresh, arbitration, backpressure and commit checks reduce achievable throughput. The AXI width and clock give no guarantee of real-time operation.
* The cache holds six block rows, four for one stripe and two neighbors. The shared search reads 11 × 16 columns and then 17 selected words per inter block. With one issue per clock, 193 × block_count / clock is a lower bound for this serial cache work. It rises from 4.15 ms at 480p to 18.90 ms at 1080p even before refill and stalls. A full-budget packet then needs another 33⅓ ms if a complete picture is released after search. A larger DRAM alone cannot remove this constraint.

### Why 540p requires new banking for F

[Map receipts](banks.csv) use each radio image's `dual_impl.mrp` and hierarchical `rpt_bridge_top_x4_areasrr.htm`. The LFCPNX-100 has 208 embedded RAM blocks (EBRs) and seven large blocks (LRAMs). F mapped to 199 EBRs and five LRAMs. H mapped to 148 and one. Both include 48 EBRs for the stripe data and one EBR in the spatial predictor. The F backing store alone uses 120 EBRs and four LRAMs. The other logic and FIFOs differ between designs.

The F backing store places alternating blocks in two banks. Each parity needs 17 × block_count / 2 words, each 128 bits. The four parallel LRAMs hold 16,384 even words. Thirty groups of four 512 × 32 EBRs hold 15,360 odd words. At 480p each side needs 15,232 words. At 540p each side needs 18,360. Keeping the four LRAMs and putting the excess in the same EBR width would need 16 EBRs for even overflow and 144 EBRs for odd records. The cache still needs 48. Keeping the remaining 31 EBRs unchanged yields **239 EBRs**, 31 above the available count.

This is a count for a specific packing rule. It does not rule out a better layout. Design J used collocated prediction at 540p on hardware with 189 EBRs and five LRAMs. A redesign could repack the two unused LRAMs or trade cache capacity for search work. The current cache's 512-word banks need 476 words at 480p and 510 at 540p. At 720p they would need 680 words. The projected counts in `memory.csv` assume a second depth bank there, unchanged residual buffers and four-lane-wide EBR groups. They are arithmetic estimates. They do not establish placement or timing. Even allocating all 208 EBRs at 512 × 32 and all seven 512-Kibit LRAMs gives 884,736 usable bytes in these widths, less than a single 720p reference.

## Quality evidence

### Matched sender experiment near 784 kb/s

[Four measured runs](matched-480.csv) compare the old stretch budget with the revised radio budget. Both use the identical `g001c5q15k45j` host policy, 45-frame refresh cap, 14 actual keys, and 784 kb/s admission and payload serialization. The script verifies matching raw, native and conditioned input hashes and key indices across images. The two flight prefixes have 270 pictures each. These are calibration data. The held scores compare all decoded pictures to the same original source ticks without the link deadline. The 50 ms scores include recorded sender timing and modeled serialization, holding the last eligible picture. These comparisons exclude receiver filtering.

| Store and budget | Mean kb/s | Peak 30 frames, B | Held VMAF | 50 ms VMAF | 50 ms SSIM | Delivery p95 ms | Late / 540 |
|---|---:|---:|---:|---:|---:|---:|---:|
| F stretch | 733.07 | 98,872 | 27.35 | 22.33 | 0.6901 | 185.59 | 161 |
| F radio | 718.20 | 96,453 | 26.91 | 26.91 | 0.7869 | 40.64 | 0 |
| H stretch | 733.10 | 98,872 | 27.34 | 21.03 | 0.6739 | 191.30 | 197 |
| H radio | 718.21 | 96,451 | 26.89 | 26.89 | 0.7870 | 41.21 | 0 |

**The run averages conceal the queueing risk.** A 30-picture group on the original settings could exceed 98,000 bytes, forcing the host gate to wait even though each run averaged below 784 kb/s. The gate limited actual time-based admission to at most 98,000 bytes in every sliding second. Reducing the tile threshold from 3,269 to 3,186 bytes and reducing the corresponding outer-block allocation cost roughly 0.44 held VMAF. Deadline VMAF rose by 4.58 for F and 5.86 for H. This is a measured local tradeoff. There is no basis for extrapolating these slopes to another bitrate or scene.

### Earlier size and rate checks

[Design K](measured-k.csv) provides a five-size physical screen at an **800 kb/s** cap, with separate modeling of the 800 kb/s FIFO. It uses collocated prediction and a different transport. Each file supplied its first 30 native pictures with one key. For each size the camera was excluded and all 16 recordings contributed equally. Quality compares bicubic display reconstructions with the original 1080p source. The 50 ms VMAF means were 8.21, 10.07, 10.82, 10.77 and 7.69 in increasing height order. At 1080p, 458 of 480 pictures missed the deadline. For the first two flights only, the corresponding means were 8.47, 7.61, 7.48, 5.28 and 4.78. The flight clips rank the sizes differently from the suite.

In the separate K full-file comparison at 480p and 540p, both sizes had zero modeled misses across 14,850 pictures each. At 540p the suite gained 0.55 VMAF and lost 0.0040 SSIM. The mean of the two flight clips fell by 0.19 VMAF. The two sizes averaged 715.46 and 729.06 kb/s with equal scene weighting. This comparison includes the encoder's actual rate response. No 720p or 1080p full-file K quality claim follows from it.

[Earlier 1080p quad results](prior-rate.csv) are a separate reference from the continuous-footage r7s8 hardware run. The two 30 fps lanes averaged 8.744 and 13.621 Mb/s with 62.51 and 79.60 equal-scene VMAF. Its 5 and 2 Mb/s caps used 10 and 5 coded fps respectively, holding pictures on the 30 Hz timeline. This older design used different encoder logic and consecutive 30-picture VMAF windows. None of its quality values enter the F/H or K calculations. No VMAF is estimated for untested sizes or rates.

## Reproduction and scope

From a copy of the published scaling folder, run `python3 -B model.py --offline` to regenerate the four scenario tables using the included summaries and [packet lengths](packet-lengths.csv). The lengths are one space-separated series of packet byte counts per clip. This path leaves the empirical tables unchanged. It reproduces the arithmetic without video, a device or vendor software.

To regenerate the empirical tables and scenarios together, run from `fpv800/pilot/paper/scaling` in the original project checkout with the archived records and the continuous-footage benchmark receipts. The numerical script uses the Python standard library. The figure uses system Pycairo and DejaVu Sans.

```sh
/usr/bin/python3 -B model.py
/usr/bin/python3 -B figure.py
pdfinfo scaling.pdf
pdffonts scaling.pdf
```

Paths in [inputs.csv](inputs.csv) are relative to `fpv800` except for the home-relative external suite receipt paths. They identify the exact small input files used. The script compares the benchmark manifest to the archived project copy and checks per-session source digests where available. It does not process raw video. No new synthesis, placement, routing or board programming is required.

* The paired lists and summaries come from `pilot/results/{sweep,tune}_{sessions,summary}.csv`. The burst study uses `pilot/results/radioF_{sessions,summary}.csv` with the corresponding `pilot/records` receipts.
* Mapped F and H input files and hierarchy reports live under `{F,H}/build/map_radio`. See `last_ram.sv`, `motion_cache.sv`, `motion_axi.sv` and `ingress_pair.sv`. The J reference uses `J/last_ram.sv` and `E/results/implementation.csv`.
* The independent size study uses `E/results/{profiles,scenes,memory}.csv`, group `boardK` for the short test, `boardK-full` for the first long test and `boardK-refresh-full` for the separate refresh experiment. The quad study uses `~/Videos/certuspro-suite/unique/evidence/r7s8-unique/measurements.csv`.
* Delay is a model referenced to presentation ticks. Sensor exposure, physical radio behavior, decoding, scanout and pilot response are outside its scope. A favorable result alone cannot establish flight safety.
