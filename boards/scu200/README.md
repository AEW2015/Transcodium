# SCU200 prototype build and evidence inventory

**Evidence snapshot · December 7, 2026.** The SCU200 on Geto sustained two UHD ProRes inputs at 60 fps apiece and four UHD ProRes inputs at 30 fps apiece. Both images downscale and encode restricted 1080p AV1. The Rev B board has part `xcsu200p-sbva1024-2-e` and 4 GiB LPDDR5X. Vivado 2026.2 implemented a 200 MHz codec domain and an independent 250 MHz PCIe domain. The host negotiated PCIe Gen4 ×4. [Consolidated build and replay](source/README.md#recreate-the-board-project)

The FPGA accepts compressed pictures, decodes them, downscales to 1080p, encodes AV1 and returns compressed bytes over PCIe. Linux supplies packet data, timestamps and controls, and collects output and telemetry. Software decoding is used to verify the capture. The qualified HEVC and ProRes designs are **separate FPGA images**.

## Native compressed-to-compressed results

The multi-stream runs use progressive 3840×2160 ProRes 422 Standard input and 1920×1080 AV1 output. FPGA logic decodes, scales, and encodes all streams. The host submits compressed packets and captures the DMA-fenced outputs. The tests replay short segments of distinct natural scenes. [Workloads and reproduction](../../docs/scu200-streaming-prores.md#four-distinct-uhd-scenes)

| Mode | Duration | Pictures checked against the model | Peak release-to-completion | 100 ms misses |
| --- | ---: | ---: | ---: | ---: |
| 2×60 fps, AV1 Level 4.1 | 30 min | 216,000 | 30.98 ms | 0 |
| 4×30 fps, four AV1 histories | 60 min | 432,000 | 31.63 ms | 0 |
| 4×30 fps, queued capture to disk | 20 min | 144,000 | 30.60 ms | 0 |
| 4×31 fps, alternate stream pairing | 1 min | 7,440 | 28.64 ms | 0 |

Libdav1d and libaom each verified the first 120 pictures per stream of the endurance runs and every picture of a separate five-minute four-stream run. The four-stream image reuses two physical pipes, alternating inputs and keeping reference state for four independent outputs.

The single-stream records below use progressive 3840×2160 → 1920×1080 pictures. Endurance runs use repeat playlists paced at 30 fps. Throughput is measured after warm-up. Each capture passed stock libdav1d and libaom reconstruction checks, including the stress case below the cadence target. [Single-stream capture records](../../benchmarks/scu200/native-captures.json)

| FPGA input route and fixture | Pictures | Steady FPS | Backlog change (ms) | Verified AV1 bytes |
| --- | ---: | ---: | ---: | ---: |
| HEVC restricted synthetic, neutral chroma | 18,000 | 30.00003 | −0.541 | 34,785,000 |
| HEVC Main IDR, natural-color Boat and Tears of Steel | 18,000 | 30.00046 | −9.293 | 125,217,000 |
| HEVC Main IDR/skip-P, two-picture Boat pair | 18,000 | 30.00025 | −4.937 | 53,998,386 |
| ProRes 422 Standard, directed color pair | 18,000 | 30.00004 | −0.732 | 52,335,000 |
| ProRes 422 Standard, q48 Tears of Steel pair under 192 KiB per picture | 18,000 | 30.00003 | −0.546 | 64,219,469 |
| ProRes 422 Standard, ordinary Tears of Steel pair, approximately 2.08 MB per picture | 18,000 | 30.00002 | −0.396 | 62,257,561 |
| ProRes 422 Standard, grain stress pair, approximately 4.11 MB per picture | 120 | 23.153 | Cadence gate failed | 558,910 |

The ordinary ProRes run had a median submit-to-completion latency of 64.22 ms with two pictures in flight. It sustained 30 FPS even though each individual picture took more than one 33.33 ms frame period to complete. The host capture reports both latency and cadence. Two occupied queue slots belong to **one stream**. [Capture records and field definitions](../../benchmarks/scu200/README.md)

The earlier queued HEVC baseline delivered 24.207 FPS across the same 18,000-picture synthetic workload. The optimized neutral-chroma image reached 36.161 FPS unpaced over 300 pictures and 35.939 FPS on an independent 300-picture fixture. A natural-color HEVC IDR unpaced replay reached 32.356 FPS over 360 pictures. These short runs are capacity measurements for their respective fixtures.

### Feature scope

| Feature | Evidence and remaining scope |
| --- | --- |
| HEVC input | Restricted Main 8-bit natural-color IDRs and all-skip P pictures on the native bench. General P-slice reconstruction, nonzero motion, broader residual and filter coverage, B pictures, and Main 10 need independent qualification. |
| ProRes input | Progressive 10-bit 4:2:2 Standard fixtures decoded on board, with restricted 8-bit 4:2:0 AV1 output. Proxy, LT, HQ, 4444, alpha, interlaced input and wider slice/packet coverage each need explicit tests. |
| AV1 output | Stock-readable keyframes and selected inter tools, fixed quantization and limited coding decisions. General partition, motion, residual, loop filter and practical rate control are open. The 200 MHz 4K30 wide-search experiment is an isolated sizing route for a different workload. |
| Scaling | Native 2:1 UHD → HD qualified. Raw 1080p NV12 → 720p AV1 passed a joined RTL check and its scaler wrapper routed out of context. Native 720p and same-size or arbitrary-ratio transcode are open. |
| Codec matrix | Two input routes to AV1 have physical evidence. Of the nine eventual AVC/HEVC/AV1 delivery-to-delivery directions, only restricted HEVC → AV1 has a qualified native route. AVC and AV1 input, AVC and HEVC output, and same-codec re-encodes remain open. |
| Parallelism | Two independent ProRes streams at 60 fps or four at 30 fps through two physical engines. Mixed codec formats, 120 fps on one stream and seamless runtime codec switching require separate results. |
| System | Linux native capture and independent FFmpeg-based verification. Integrated FFmpeg acceleration, Jellyfin, M.2 link/thermal sizing, DFX and power qualification remain project work. |

## Routed image comparison

Counts include the PCIe, LPDDR and codec shell. BRAM tiles use 36 Kb equivalents, with each RAMB18 counting as half a tile. Device totals are 99,840 LUTs, 199,680 FFs, 192 BRAM tiles and 384 DSPs. These full images use zero UltraRAM.

| Integrated image | LUTs | FFs | BRAM tiles | DSPs | Codec setup slack at 200 MHz | Setup-only fMax estimate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| HEVC repaired queued baseline | 37,446 | 43,651 | 88.5 | 13 | Whole-image +0.014 ns | — |
| HEVC synthetic neutral, queued read16 | 33,308 | 41,814 | 80.5 | 13 | Whole-image +0.085 ns | — |
| HEVC Main IDR, natural color read32 | 68,438 | 59,328 | 96.5 | 87 | +0.027 ns | 201.1 MHz |
| HEVC Main IDR/skip-P, registered read16 | 70,061 | 61,488 | 144.5 | 87 | +0.031 ns | 201.2 MHz |
| HEVC Main IDR/skip-P, registered read32 | 70,125 | 61,478 | 144.5 | 87 | +0.003 ns | 200.1 MHz |
| ProRes 422 Standard, read16 | 35,685 | 48,183 | 94.5 | 48 | +0.014 ns | 200.6 MHz |
| ProRes 422 Standard, read32 | 35,865 | 48,187 | 94.5 | 48 | +0.030 ns | 201.2 MHz |
| ProRes with pipelined 128-byte PCIe requester | 36,913 | 48,634 | 94.5 | 48 | +0.007 ns | 200.3 MHz |
| ProRes with single-beat packet store and codec timing cuts | 38,046 | 52,296 | 94.5 | 48 | +0.045 ns | 201.8 MHz |
| ProRes with four-beat packet writes and codec timing cuts | 38,302 | 51,755 | 94.5 | 48 | +0.064 ns | 202.6 MHz |
| ProRes with four-beat packet writes and rereads | 38,747 | 51,340 | 94.5 | 48 | +0.071 ns | 202.9 MHz |
| Two ProRes streams, AV1 Level 4.1 | 55,666 | 61,939 | 172 | 142 | +0.087 ns | 203.5 MHz |
| Four ProRes streams, shared physical pipelines | 55,685 | 61,951 | 175 | 142 | +0.101 ns | 204.1 MHz |

200 MHz is the highest qualified codec operating point in this inventory. The estimates use `1000 / (5.000 − codec setup slack in ns)` on the existing route. Qualifying a higher frequency requires new clock generation, full timing and CDC checks, and native replay. The two- and four-stream images use 89.6% and 91.1% of available BRAM. The HEVC read32 IDR/skip-P image uses 75.3% of BRAM and has 3 ps codec setup margin.

### Retained image identifiers

SHA-256 receipts identify historical PDIs. Build data and receipts are in the SCU200 lab workspace. See the [artifact paths](../../benchmarks/scu200/README.md#lab-source-map).

| Release | SHA-256 |
| --- | --- |
| HEVC queued neutral read16 | `a7531245e2d588d200038639fdd5ab3ef42695ae9a02b5938ed7f05e1e7d67cc` |
| HEVC natural-color IDR read32 | `9b0a18d60c7f21f065afa940ec407ccbcc7864d3dcb704746bc63cb3a76f3711` |
| HEVC IDR/skip-P read16 | `ad45a748b7a607425b56b06c45c7dcdf09f6e5e3f21f9990d12c46aef9433c85` |
| HEVC IDR/skip-P read32 | `68bca955a5f2dd07309a6ecb1228e105c5296617fd75710c8c84d92251c66a99` |
| ProRes read16 | `eea094500543ea23fc869621a5d60cd8492c47541031d1bdd61c5f68abf728ab` |
| ProRes four-beat writes and rereads | `b42ec309d3b084c3f506263cea98311dd8efe23cdaf3abd92a539d48235268c5` |
| ProRes two streams, AV1 Level 4.1 | `260f167de7b3c1d65097116c74ee9aa800ea23a2f37e7b547cc9f2e9d994082a` |
| ProRes four streams | `ecd5205a8a3a4316a06bed41a4d341352d2b6a702f6a53b028b0a25a710d56b6` |

## Platform and block experiments

| Build or experiment | Evidence |
| --- | --- |
| MicroBlaze V and LPDDR5X | Rev B UART and memory bring-up tested 256 KiB at one mapped aperture. This is a bring-up test; a full-range and worst-case video contention benchmark is separate. |
| Gen4 ×4 XDMA and lean native DMA | PCIe bring-up used XDMA and a custom DMA endpoint. The standalone lean benchmark reached **7.122 GB/s H2C** and **6.942 GB/s C2H** on large transfers. Small compressed-packet fetch behavior depends on request size, latency, and memory arbitration. |
| Raw 2:1 scaler | Physical stand-alone test generated 48 NV12 UHD inputs and checked 1080p output at **38.58 FPS**. |
| Raw UHD scale → AV1 | Joined simulation checked 6,148 exact output bytes and reconstructed pixels for eight inputs. Its core cadence modeled approximately 37.94 FPS at 200 MHz with synthetic pictures and without PCIe or DDR accounting. |
| Standalone AV1 encode | Board-generated 64×64 adaptive two-gray-level keyframes passed stock decode. Larger restricted color output became part of the native transcode images. |
| AV1 inter sizing | OOC narrow/wide routes used 19,317/26,523 LUTs and 292 DSPs each, with 1.5 BRAM tiles and 12 UltraRAMs each. The wide route closed at 200 MHz with +0.025 ns setup. Motion search, prediction and inverse reconstruction were sized. Full codec syntax, general decisions and the integrated memory/PCIe schedule need a separate route. |
| AV1 range arithmetic | OOC state update used 448 LUTs, 325 FFs and two DSPs. XSim matched 2,048 reference symbols at five cycles/symbol. CDF backing, carry and syntax are additional logic. |
| 1080p → 720p | Joined raw NV12 RTL produced 1,829 exact AV1 bytes with two stock decoders. The banked scaler wrapper routed at 200 MHz using 1,978 LUTs, 1,195 FFs, eight BRAM tiles and six DSPs. |
| HEVC reference-strip and retained DDR | Isolated request and strip-cache tests covered 4 KiB splits, stalls, abort and a directed 32×32 nonzero-motion case. Retained DDR replay reduced codec OOC BRAM tiles from 84.5 to 36.5 and reached 36.995 modeled FPS on the restricted replay. Integrated timing and native traffic remain open for that branch. |

## Performance and quality decisions

- **ProRes packet movement.** The earlier 32-byte requester reached 16.238 FPS on the 2.54 MB Boat pair, 18.378 FPS on ordinary Tears and 10.115 FPS on grain. The pipelined 128-byte requester raised the latter two to 22.074 and 14.165 FPS. Increasing compressed packet AXI transactions from one to four 32-byte beats then cut request overhead without changing the AV1 output. For the ordinary Tears pair, paced results progressed from 22.046 FPS with one-beat writes to 26.778 with four-beat writes and 30.002 with four-beat writes and rereads. Grain progressed from 14.130 to 18.249 to 23.153 FPS. The latest unpaced grain run reached 23.232 FPS with two full slots and 85.59 ms median job latency. Model a third descriptor slot and greater ingress/codec overlap, then verify ordered completion and reset behavior on the matched workload.
- **AV1 quality.** The synthetic neutral fixture measured 17.18 dB all-plane PSNR and 0.512 all-plane SSIM against the scaled source. A separate q48 Tears matched-rate test reported 93.49 VMAF for single-thread libaom at 844 kb/s and 0.00 for the restricted FPGA output at 865 kb/s. Functional compatibility and real-time rate are qualified only for the declared modes. Start improvements with adaptive smaller partitions, prediction and residuals, then enforce a held-out matched-rate quality gate before adding more search lanes.
- **HEVC fit.** BRAM and path timing limit straightforward duplication of the integrated IDR/skip-P image. Try retained DDR and local strips before duplicating engines. Qualify nonzero-motion reconstruction, residuals and normal closed GOPs on the integrated path.
- **Comparison target.** The commercial MA35D adds broad codec coverage, polyphase downscaling and many more simultaneous streams. Preserve measured SCU200 codec, rate, power and quality boundaries if benchmarking against AMD's published operating points. [MA35D data sheet](https://docs.amd.com/r/en-US/ds1010-ma35d/Product-Details) · [AMA SDK performance tables](https://amd.github.io/ama-sdk/latest/specs_and_features.html#performance-tables)

## Source and reproduction

The [SCU200 source tree](source/README.md) contains common transport and AV1 RTL, the HEVC and ProRes codec profiles, Vivado generation Tcl, a Linux driver and fixture-driven tests. The [lab source map](../../benchmarks/scu200/README.md#lab-source-map) identifies the original inputs and builds behind the historical measurements. The consolidated source tree has its own validation record.

The [SCU200 hardware demo plan](../../docs/scu200-hardware-demo-plan.md) defines the next two-route board demo and the later codec, resolution, cadence, and switching gates.
