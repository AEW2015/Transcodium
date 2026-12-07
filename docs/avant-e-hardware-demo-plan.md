# Lattice Avant-E hardware demo plan

Demonstrate the nine compressed-to-compressed routes from the HawkEye plan on the Avant-E Evaluation Board (`LAV-E70-EVN`, `LAV-AT-E70-3LFG1156C`), using the UMFT601X-B in FMC2/J54, LPDDR4 reference surfaces and Radiant 2026.1 with Synplify. Linux demuxes the source, submits compressed access units over FT601, collects verified outputs and muxes the resulting stream. The FPGA decodes, converts or scales the picture as specified, and encodes the output. Begin with one route per full SRAM image and a shared FT601 and LPDDR4 interface. [HawkEye PR #3](https://github.com/AEW2015/Transcodium/pull/3) · [Pinned HawkEye plan](https://github.com/AEW2015/Transcodium/blob/ece46e47fb379468b5d0b03eb2b3af6553a9e465/docs/hawkeye-hardware-demo-plan.md) · [Avant-E board guide and bench evidence](../boards/avant-e/README.md) · [FTDI module](https://ftdichip.com/products/umft601x-b/)

## Route order and current evidence

| Wave | Route | Current Avant-E evidence and first hardware test |
| --- | --- | --- |
| 1 | HEVC → AV1 | Synthetic UHD I/P/P to 1080p passed 18,000 pictures at 30 fps with zero missed deadlines on the four-beat image. Replay this control, then qualify the original Boat IDR and two stock-encoded skip-P pictures. |
| 1 | ProRes 422 Standard → AV1 | The 100 MHz parallel profile passed 120 byte-exact 1080p pictures at 30 fps and 600 byte-exact pictures at 28 fps with zero missed deadlines, alternating two generated UHD inputs. Extended 30 fps runs verified every picture and recorded deadline misses. A cropped and padded Boat packet still diverges in hardware decode. Qualify six distinct camera pictures and the sustained cadence gates. [Lattice performance plan and measurements](../boards/avant-e/prores-performance.md) |
| 2 | ProRes 422 Standard → AVC | Reuse the camera fixture and start with the upstream all-IDR I_PCM oracle. Verify SPS/PPS and reconstruction, then qualify low-delay output. |
| 2 | ProRes 422 Standard → HEVC | Reuse the camera fixture and start with all-IDR I_PCM. Verify VPS/SPS/PPS and reconstruction, then qualify low-delay output. |
| 2 | AVC → AV1 | Start with the upstream restricted 1080p Constrained Baseline PCM/skip profile. Verify scaler bypass and mix supported changed and skipped pictures. |
| 3 | HEVC → AVC | Replay the qualified UHD HEVC GOP through the 1080p AVC encoder. Verify input reference updates and output reconstruction through the GOP. |
| 3 | HEVC → HEVC | Re-encode the qualified UHD HEVC GOP at 1080p. Verify independent decode and encode reference state, fresh parameter sets and random access. |
| 3 | AVC → AVC | Use the 1080p PCM/skip fixture. Verify separate decode and encode reference state and a freshly generated AVC stream. |
| 3 | AVC → HEVC | Use the qualified AVC profile. Qualify changed and skipped pictures and verify HEVC headers, random access and reconstruction. |

HEVC → AV1 and ProRes → AV1 have Avant-E hardware results. Use the upstream restricted joined RTL and the Agilex 5 and SCU200 fixtures as oracles for the other seven routes. Record each supported profile and tool subset in the receipt. General AVC residual decoding, High-profile CABAC, UHD AVC input and production compression tools require their own qualification. [Agilex 5 board evidence](../boards/agilex5/README.md) · [SCU200 board evidence](../boards/scu200/README.md)

## Minimum simulation set

Three routes are the minimum to exercise all three decoders and all three encoders. Keep **HEVC → AV1** for the UHD Main GOP, reference reuse and the Avant command-path regression. Add **ProRes → AVC** for 10-bit 4:2:2 decode, chroma and bit-depth conversion, downscaling and the large I_PCM output path. Add **AVC → HEVC** for native 1080p bypass, Annex B emulation-prevention cases and HEVC output. The last route currently uses a software encoder. Completing this set in RTL requires a reusable HEVC RTL encoder and a joined replay. The other three-route choice that retains the baseline pairs ProRes → HEVC with AVC → AVC. It would give a same-codec check and would depend on the same missing HEVC RTL output stage.

**ProRes → AV1** was the first new route exercised on the board. It covers the conversion and scaling stages shared with ProRes → AVC. The two observed compressed inputs were 89,264 and 93,314 bytes, and the combined AV1 output was 4,238 bytes. AVC I_PCM access units in the staged tests were approximately 3.15 MB each, above the current Avant-E request and response capacities.

### Replayed 1080p results

These Verilator replays use the Avant checkout's shared codec sources and SCU200 diagnostic harnesses, with deterministic stalls. Joined codec runs pass compressed input through a single RTL pipeline. Staged runs pass a checked raster or macroblock stream between RTL simulations. The shared codec runs exercise the codec and AXI memory model. The earlier HEVC → AV1 baseline also exercises the Avant command interface.

| Route | Scope | Verified result |
| --- | --- | --- |
| ProRes → AV1 | Joined codec RTL | Two distinct generated UHD ProRes 422 Standard pictures, 24,883,200 exact decoded NV12 bytes and 6,220,800 exact scaled bytes. 4,238 AV1 bytes matched the encoder oracle and both dav1d and libaom verified reconstruction. |
| ProRes → AVC | Staged RTL | Same two ProRes inputs. 6,299,580 exact AVC bytes and exact stock-decoded pixels. |
| HEVC → AVC | Staged RTL | Synthetic UHD IDR/skip-P and a separate original Boat IDR/skip-P test both passed. Each run matched 24,883,200 decoded bytes and 6,220,800 scaled bytes, and produced 6,299,580 exact AVC bytes with exact stock-decoded pixels. |
| AVC → AV1 | Staged RTL | Three distinct native 1080p AVC I_PCM pictures. 6,358 exact AV1 bytes and matching reconstruction with dav1d and libaom. The AVC decoder also recovered after a malformed input and reset. |
| AVC → AVC | Staged RTL | Same three AVC inputs. All 9,449,374 emitted bytes matched the independent Annex B fixture. |
| AVC → HEVC | RTL decode and software encode | Three AVC inputs decoded in RTL. Libx265 emitted 25,247 lossless HEVC bytes, and stock HEVC decode matched the RTL-decoded raster. |

## Output resolution and cadence gates

| Output | Acceptance |
| --- | --- |
| **1080p, 1920 × 1080** | Run each route as a single progressive 8-bit 4:2:0 stream with six or more distinct pictures at functional bring-up. For cadence, release 19,200 pictures in ten minutes at 32 fps and require delivery above 30 fps, bounded queues, and zero drops, duplicates or deadline misses. Declare the playout budget before the run. ProRes → AV1 also has a 40 fps gate with 24,000 verified outputs. |
| **1440p, 2560 × 1440** | Verify at least six distinct hardware outputs on every route, from native 1440p or larger input. Measure delivered cadence. Validate native bypass and UHD-to-1440p 3:2 scaling where used, including chroma phase, rounding, coded edges and visible crop. The first ProRes → AV1 performance target is 24 fps. |
| **UHD, 3840 × 2160** | Start with ProRes → AV1 and HEVC → AV1 at native UHD output with geometric scaling bypassed. Preserve required chroma and bit-depth conversion. Record fit, timing, highest verified cadence, LPDDR4 traffic and the limiting stage. Use 15 fps as the first performance target once the route is feasible. |

The existing 30 fps control uses UHD input and 1080p output. Use changing and high-detail material within each declared profile for cadence tests, replay only complete GOPs, and report the number of distinct source pictures. Count each deadline from scheduled release to a complete, host-readable output.

## Board interface and throughput

- **FT601.** Keep the tested 32-bit synchronous 245 FIFO at 66.67 MHz and the existing `0x02`/`0x82` endpoints for bring-up. The bench negotiated USB High Speed at 480 Mb/s. Record negotiated speed, then qualify SuperSpeed and measure sustained host-to-FPGA and FPGA-to-host payload rates, including simultaneous host requests under FIFO turnaround. PCM near 3.15 MB per output would require about 101 MB/s at 32 fps in that direction alone, above the High Speed line rate even before overhead. Keep results tied to the tested link mode. [FTDI module datasheet](https://ftdichip.com/wp-content/uploads/2024/10/DS_UMFT60x.pdf)
- **Host ABI.** Preserve the current control commands for reproducible baselines. The `natural` command accepts up to 196,608 input bytes and returns a 16,384-byte reply with a 12-byte footer. Introduce versioned route and geometry discovery and bounded variable-length transfers before admitting multi-megabyte fixtures. Report input and output capacities, queue depth, supported profiles and formats, image identity, sequence and stream epoch. Exercise exact-fit, oversize, short transfer, FIFO stall, stale reply, timeout and restart cases. Add multiple in-flight requests only with tested ordering, bounded buffering and backpressure.
- **LPDDR4.** Verify training and exercise the reserved address ranges with the codec idle and running. Budget separate pitched reference slots, parameter sets, bitstream buffers and AXI fences. Packed 8-bit 4:2:0 occupies 3,110,400 bytes at 1080p, 5,529,600 bytes at 1440p and 12,441,600 bytes at UHD. At 30 fps, one write and reread costs about 187, 332 and 747 MB/s respectively, before padding, reference traffic or host staging. Check pitch, alignment, slot bounds, partial beats, 4 KiB burst boundaries and commit after AXI completion. Preserve the synthetic four-beat path as a measured control. [Avant-E AXI and protocol tests](../boards/avant-e/README.md#simulate)
- **Codec and geometry.** Profile HEVC parser progress and surface backpressure, the ProRes decode and scaling stages, and PCM reader and packer service. At 64 × 64, AV1 output grows from 510 superblocks at 1080p to 920 at 1440p and 2,040 at UHD. Verify coded dimensions, headers, edge padding and visible dimensions in a stock decoder before measuring the larger modes.

## Implementation and bench sequence

1. **Reproduce the baseline.** Pin the Radiant build, source revision, FMC/DDR reference export and fixture hashes. Confirm JTAG IDCODE `0x790A4043`, FMC2 voltage and pins, FT601 link speed, DDR health and image identity. Review setup and hold timing on each image before loading it. Run echo, malformed input and the four-beat synthetic GOP control. [Build and program](../boards/avant-e/README.md#build-and-program)
2. **Resolve the Boat decoder stall.** The timing-qualified 50 MHz `natural` image captured all 180,098 bytes. Replays stopped at 204 and 214 bytes with matching prefix checksums and decoder ready held low. Add a triggered capture of Annex B/RBSP handshakes, CABAC state, decoder queues and surface backpressure at the first persistent stall. Compare the first divergence with the same RTL fixture under AXI stalls. Require three byte-exact hardware outputs and both decoder checks, then run the 600-picture 30 fps paced diagnostic and report achieved rate and misses. The 600-picture diagnostic precedes the 32 fps acceptance run. [Boat replay notes](../boards/avant-e/README.md#natural-color-boat-replay)
3. **Qualify the other routes and larger rasters.** Run the joined RTL fixture with stalls and malformed inputs, then use the same input and oracle on the routed hardware. Qualify FT601 transfers at each route's actual maximum inputs and outputs before timing that route. Complete the 1080p functional replay before endurance, then run the 1440p matrix and the two native UHD feasibility tests.
4. **Run the route and resolution playlist.** With exclusive bench access, demonstrate ProRes → AV1, HEVC → AV1, then ProRes → AV1 again. On a qualified AV1 route, demonstrate output switching from 1080p to 1440p and back. Stop admissions, drain or abort outstanding requests, load the compatible full SRAM image if needed, and re-probe USB, image identity and DDR readiness. Start a fresh stream epoch at random access with fresh headers. Check the last frame before and first frame after each switch, including rejection of a stale completion. Exercise recovery to the known-good image and restore the starting SRAM image after the run. Live partial reconfiguration would require a separate device and tool flow qualification, including preservation of the active host interface and static state.

## Pass criteria and demo evidence

- For each route and mode, record the source revision, tool version, fixture and bitstream hashes, image identity, USB mode, DDR status, routed timing, timestamps and verified output count. Compare encoded bytes for deterministic paths and independently verify reconstruction, dimensions, profile, random-access points and frame order with a stock decoder. Record bitrate and source-relative quality separately.
- Break out FT601 write and read times, FPGA work and AXI waits with device counters, and total scheduled-release-to-output latency. Record warmup, drain, queue high-water marks, drops, duplicates, deadline misses and latency percentiles. Include exact replay commands and the matching capture or CSV.
- The demo record includes nine 1080p cadence receipts, the additional ProRes → AV1 40 fps receipt, nine 1440p functional receipts, both UHD feasibility results and the route and resolution switch transcript. Show the active image or mode, independently decoded output and verified picture count during the playlist. [Shared qualification methodology](architecture.md#qualification-and-benchmarking)
