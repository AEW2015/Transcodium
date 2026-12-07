# SCU200 streaming ProRes to AV1

The grain workload exposes two different limits. Geto's two-slot image needed about 85 ms per picture from admission through publication, while two slots at 30 fps allow 66.7 ms of mean residence. With the codec already working on queued pictures, its simulated completion interval was about 30.7 ms. Removing the full-picture DDR barrier can lower slot residence. Sustaining 60 fps also requires a wider compressed-data path and more decoder work per clock. [Geto baseline and queue experiments](scu200-fpga-transcode-architectures.md#grain-experiments-on-geto)

## Fuse reconstruction, downscale and encoder statistics

The streaming pipeline consumes the ProRes IDCT's eight-sample, 10-bit planar beats in decoder block order. It performs the existing 4:2:2 to 4:2:0 conversion, rounded 2:1 box scaling and accumulation into 32×32 AV1 blocks as rows arrive. Line memories pair neighboring rows at each horizontal position. Each of the 2,040 output blocks stores three 20-bit sums. The accumulator needs 15,300 bytes of logical sum storage per picture, plus line memory. The encoder receives the sums through a ready/valid stream after the decoder accepts the whole picture. A rejected picture clears its partial sums before the next picture can commit. [Streaming codec RTL](../boards/scu200/source/rtl/prores/prores_transcode_stripe.sv) · [Downscale and accumulation RTL](../boards/scu200/source/rtl/prores/spatial_plane_sums.sv)

This preserves the restricted encoder's rounding, prediction, reference updates and entropy coding. The technique carries over to a higher-quality codec through stripe-local pixels and bounded filter halos. A general inter encoder also needs reconstructed references and residual blocks, so this prototype's three sums per block apply to the current encoder profile.

## Matched grain simulation

Both paths consumed two compressed UHD grain packets back to back with the same decoder and encoder settings and deterministic output stalls. The current pitched surface path used the repository's stressed AXI memory model. The streaming path received 4,107,530 and 4,107,934 compressed bytes in the same order and produced the same 14,930 OBU bytes. Libdav1d, libaom and the independent reconstruction oracle passed. A truncated packet was rejected before any AV1 output, and the same simulator instance then accepted the two valid packets.

| Metric | Pitched frame in DDR | Streaming ProRes |
| --- | ---: | ---: |
| First picture latency at a modeled 200 MHz | 53.755 ms | 31.646 ms |
| Second picture latency at a modeled 200 MHz | 55.111 ms | 33.001 ms |
| Interval between the two completions | 30.701 ms | 30.698 ms |
| Pixel AXI payload for both pictures | 51,425,280 bytes | 0 bytes |

The 22.1 ms latency reduction exceeds the approximately 18.3 ms reduction indicated by the two-slot native residence budget. Confirm this on the board because the simulated feed starts at the codec's byte interface and omits host ingress time. The completion interval shows that the decoder remains the throughput limit once consecutive packets are available. [Matched test runner](../boards/scu200/source/tests/run_prores_stripe.sh) · [Out-of-context Vivado flow](../boards/scu200/source/tests/route_prores_stripe.tcl)

The observed 25.7 MB of pixel traffic per picture corresponds to 1.54 GB/s removed at 60 fps and 3.09 GB/s at 120 fps for this geometry. The retained compressed input store still writes and reads about 4.11 MB per grain picture, or 0.49 GB/s combined at 60 fps.

The two-lane streaming design also passed queued XSim at 250 MHz PCIe and 200 MHz codec. Under the same simulated PCIe response latency and compressed DDR settings, the first fenced completion moved from 79.530 to 56.450 ms after submission. The simulation observed zero pixel AXI transactions and preserved the decoded AV1 output. A separate three-picture generated ProRes fixture reproduced the exact DDR-path AV1 stream and passed both stock decoders.

### Choose decoder lanes using grain

The larger change comes from using the latency savings together with sufficient entropy work per cycle. In the streaming path, three entropy lanes reduced the interval by 22.2% compared with two. A fourth lane saved 3,859 cycles, about 0.019 ms at 200 MHz. Both variants preserved the same OBU bytes. This establishes a three-lane candidate and gives a direct test for the next shared-stage bottleneck.

| Entropy lanes | Grain completion interval | Equivalent rate at 200 MHz |
| --- | ---: | ---: |
| 2 | 6,139,656 clocks | 32.58 fps |
| 3 | 4,774,883 clocks | 41.89 fps |
| 4 | 4,771,024 clocks | 41.92 fps |

These are two-picture codec-only measurements. The three-lane queued XSim run with modeled host completions, compressed DDR staging and the vendor asynchronous FIFOs reached 26.041 ms between fenced completions. The first fenced completion arrived 49.591 ms after submission. All 14,930 AV1 bytes matched and there were zero frame-surface AXI transactions. At this input size, a 40 fps run needs about 164.4 MB/s of compressed data. The released single-outstanding PCIe path took about 26–27 ms per grain picture in native telemetry. That puts a native 40 fps run near the ingress limit even if the codec and scaler sustain it.

| Isolated codec at 200 MHz | LUTs | FFs | BRAM tiles | DSPs | Setup slack | Hold slack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Pitched DDR, two entropy lanes | 10,426 | 10,628 | 34.5 | 44 | +0.229 ns | +0.019 ns |
| Streaming, two entropy lanes | 14,634 | 10,021 | 36.5 | 44 | +0.193 ns | +0.041 ns |
| Streaming, three entropy lanes | 16,172 | 10,454 | 42.5 | 44 | +0.084 ns | +0.027 ns |

These routes predate the single-write-port sum-bank revision. In the two-lane comparison, the sums and line banks used 4,208 additional LUTs and two BRAM tiles to remove the pixel surface traffic. The board route also changes the memory interconnect because only the compressed packet mover uses LPDDR for video.

## Design a 60 fps datapath

At 200 MHz, 60 fps gives each stage 3.333 million clocks per picture. The stage counters showed 4,475,250 clocks of quant-matrix and reconstruction activity with one vector datapath, including 2,073,600 accepted eight-sample beats and zero downstream sample stalls on each grain picture. Even unlimited input bandwidth leaves that reconstruction path above budget.

The dedicated row and column IDCT passes overlap through the existing transpose and output banks. Both passes retain the fixed-point rounding and output order. In XSim, the shared and parallel variants agreed on all 4,096 reconstructed samples for a continuous run and again with randomized input and output stalls. The continuous test drained in 627 clocks with separate passes and 1,038 clocks with the shared datapath. At full picture size the parallel design used 2,810,700 reconstruction clocks, or 14.054 ms at 200 MHz.

One byte per codec clock carries at most 200 MB/s. The 4.11 MB grain input needs 246.6 MB/s at 60 fps. The wide codec presents up to two sequential bytes to the parser and writes slice scratch through even and odd BRAM banks. The parser consumes one byte when parsing metadata or reaching a plane boundary. The upstream buffer then holds the remaining byte until it can be accepted. The entropy scheduler overlaps independently coded slices on four workers and commits each result in source order.

| Stream-fed RTL profile | First interval between completions | Post-warmup interval | Equivalent post-warmup rate at 200 MHz |
| --- | ---: | ---: | ---: |
| One input byte, three entropy workers, shared IDCT | 23.874 ms | — | — |
| One input byte, three entropy workers, parallel IDCT | 23.503 ms | — | — |
| Two input bytes, four entropy workers, parallel IDCT | 16.262 ms | 14.861 ms, mean of ten intervals | 67.29 fps |
| Two input bytes, five entropy workers, parallel IDCT | 15.532 ms | 14.134 ms, mean of two intervals | 70.75 fps |

For the four-worker test, both stock AV1 decoders and the reconstruction oracle verified all 12 pictures. The 61,030 OBU bytes also matched the pitched DDR control. The fifth worker is an option if clip diversity exposes entropy stalls that exceed the four-worker margin. The four-worker codec-only steady result leaves about 1.8 ms per picture for stalls before it falls below 60 fps. [Wide codec wrapper](../boards/scu200/source/rtl/prores/prores_transcode_stripe.sv) · [IDCT comparison](../boards/scu200/source/tests/prores_idct_passes_tb.sv)

The isolated four-worker wide codec routed at 200 MHz with +0.016 ns setup slack and +0.039 ns hold slack. It used 11,904 LUTs, 10,852 FFs, 51.5 BRAM tiles and 69 DSPs. The single-write sum memories mapped to block RAM. That accounts for much of the LUT reduction against the earlier streaming builds. The routed resource count covers the codec with its two-byte input interface. The packed clock bridge, host requester and platform static logic have separate implementation costs.

The wider PCIe simulation used 256-byte aligned host requests, 16-beat compressed DDR reads and packed beats with their byte masks through the vendor clock-crossing FIFO. With a modeled 177-cycle host completion response at 250 MHz, the first completion arrived in 32.152 ms and the next arrived 16.308 ms later. Two fenced outputs matched the same 14,930 AV1 bytes with zero frame-surface AXI transactions. Reusing both descriptors for two more pictures preserved all four fences and 24,150 AV1 bytes. The largest gap was 17.225 ms on the first reused slot. The two slots recycled after 33.537 and 33.533 ms, about 0.2 ms beyond the 33.333 ms slot budget at 60 fps. The extra decoder capacity is available once ingress stays ahead of reconstruction. The generated SCU200 block design validated its wide wiring with `prores-stripe-wide`.

A 120-picture scheduling projection used the two reused slots' telemetry, approximately 14.94 ms ingress, 18.57 ms codec latency and 0.02 ms egress, together with the 14.86 ms steady codec initiation interval. With two packet slots it projected 59.65 fps paced and 10.88 ms of steady backlog growth. Three packet slots and the same two active codec pictures projected 60.00 fps paced with flat backlog, and 66.94 fps unpaced. The third slot result comes from the scheduling model. Hardware qualification also needs the deeper queue's storage, DMA and host descriptor paths. [Packet-slot replay model](../boards/scu200/source/tests/replay_packet_slots.py)

The known three-slot scheduler closed 250 MHz using 882 LUTs and zero BRAM or DSPs in isolation. A third input and result allocation reserves another 4.25 MiB of LPDDR address space with the current 4 MiB input and 256 KiB result strides. A complete integration must maintain descriptor ownership through output fencing, keep two active codec pictures, and verify warm restart and slot reuse on all three indices. [Three-slot implementation and verification](scu200-fpga-transcode-architectures.md#grain-experiments-on-geto)

Run the 12-picture codec test with a prepared two-picture ProRes fixture.

```sh
cd boards/scu200/source
SCU200_STRIPE_LANES=4 SCU200_STRIPE_PARALLEL_IDCT=1 SCU200_STRIPE_WIDE_INPUT=1 \
  SCU200_STRIPE_REPEATS=6 tests/run_prores_stripe.sh /path/to/prores-fixture
```

Use the larger grain packets when evaluating capacity. The runner also generates a smaller stock ProRes fixture when called without a fixture path. Run the IDCT comparison with `xvlog --sv rtl/prores/prores_idct8_interleaved.sv tests/prores_idct_passes_tb.sv`, `xelab prores_idct_passes_tb -s passes`, and `xsim passes -runall` from a Vivado-enabled shell.

`tests/run_prores_packed_pcie.sh /path/to/prores-fixture` exercises both PCIe descriptors twice in XSim. It derives expected packets from the software encoder model, checks each output fence and decodes the result with both stock decoders. It uses the first two input pictures and carries the AV1 reference state across the replay. The bench build and default simulation use 128-byte reads. Set `SCU200_PACKED_PCIE_REQUEST_BYTES=256` to reproduce the wider request experiment or `SCU200_PACKED_PCIE_COMPLETION_BYTES=128` to exercise coalesced 128-byte completions. The separate 256-byte replay of the two odd-length motion packets also passed, with 18,395 AV1 bytes and four output fences after descriptor reuse.

## Board timing investigation

The first full three-worker board route had −0.337 ns setup slack on the 200 MHz codec clock. Its worst path was 17 logic levels from the DC coefficient register to the entropy reservoir's buffer. The 250 MHz PCIe user clock met timing in the same image. An implementation retry with the verified ProRes checkpoint failed during detail placement. The routed three-worker results remain isolated or simulated.

The entropy fix keeps error handling in the coefficient commit stage while a failed plane discards any speculative reservoir advance. The exact failing register-to-buffer path disappeared from the isolated entropy implementation and worst setup slack rose from +0.148 to +0.246 ns at 200 MHz. The isolated engine used 1,055 LUTs, up from 1,001. An overflow case rejected the plane, left the DC bit count at 30 and decoded the following valid plane. The revised full codec exactly matched the pitched DDR output on the two-packet grain fixture and the held-out *Tears of Steel* fixture, including its odd compressed packet lengths. The revised queued simulation again verified all four DMA completions and output fences with exact AV1 bytes. [Entropy RTL](../boards/scu200/source/rtl/prores/prores_slice_entropy.sv) · [Overflow and recovery regression](../boards/scu200/source/tests/prores_dc_error_tb.sv)

The full wide SCU200 image routed with +0.042 ns setup and +0.010 ns hold slack, with zero failing pulse-width endpoints. The 250 MHz PCIe user clock had +0.140 ns setup slack and the 200 MHz codec clock had +0.042 ns. The image used 37,961 LUTs, 48,560 FFs, 111.5 BRAM tiles and 73 DSPs, including PCIe, LPDDR, the packed clock bridge and board control. The PDI SHA-256 is `62f7e63c140fa999d14dfd8d8608f6f2106426049948779ab34d1e248d7c6f8e`.

The 256-byte image trained at PCIe Gen4 ×4 on Geto and returned the expected BAR signature. The first ordinary picture and a separate one-picture grain replay both failed in ingress after 50.332 ms. The frozen grain counters recorded one accepted read request, one requester-completion beat and zero input DDR writes. No codec stage started. The endpoint's AER log flagged a malformed completion and recorded a completion-with-data header of 64 DWORDs, with byte count `0x100`. Geto's upstream port had a configured 256-byte maximum payload while the endpoint had a configured 128-byte maximum payload. Both reported a 512-byte maximum read request. The simulation's modeled root sent 64-byte fragments. Geto coalesced the request into a 256-byte completion and the endpoint rejected it. The bench restored the verified HEVC image and matched its retained two-picture output. [AMD PCIe completion coalescing guidance](https://docs.amd.com/r/en-US/pcie4_uscale_plus/Important-Note-For-High-Performance-Applications)

### Geto results with 128-byte reads

The compatible image kept the packed clock crossing, parallel IDCT and four entropy workers. The default board route missed setup by 0.079 ns. An additional post-route physical optimization pass closed it at +0.004 ns setup and +0.009 ns hold, with zero failing pulse-width endpoints. The 250 MHz PCIe user clock had +0.017 ns setup slack. `vivado/run.sh prores route prores-stripe-wide` applies that post-route pass when the default setup miss is near timing closure. The recovered board image used 37,962 LUTs, 48,554 FFs, 111.5 BRAM tiles and 73 DSPs. Its PDI SHA-256 is `5a72d7b8b3b998debf81c3520a9601b0484624567ab10475dd3c8dd375b980c6`. [Vivado physical optimization](https://docs.amd.com/r/en-US/ug904-vivado-implementation/Physical-Optimization)

| UHD ProRes fixture | Test | Pictures | Native steady fps | 100 ms playout misses |
| --- | --- | ---: | ---: | ---: |
| Grain, 4.11 MB per picture | Unpaced | 120 | 36.17 | — |
| Grain, 4.11 MB per picture | Paced at 30 fps | 1,800 | 30.009 | 0 |
| *Tears of Steel*, 2.08 MB per picture | Unpaced | 120 | 64.93 | — |
| *Tears of Steel*, 2.08 MB per picture | Paced at 60 fps | 3,600 | 60.001 | 0 |

Both 120-picture grain captures and both 120-picture ordinary captures matched the retained AV1 controls byte for byte. The one-minute grain run returned 8,303,710 bytes and its longest release-to-completion time was 62.94 ms. The earlier pitched-frame image returned 23.27 fps on the same unpaced grain replay. The packed design raised measured throughput by about 55%. Reused native grain slots spent 25.9–26.5 ms in ingress and about 18.55 ms in the codec on the final unpaced telemetry samples. Increasing raw Gen4 link width leaves the one-read-at-a-time service interval exposed. The next practical target is an ordered window of at least two 128-byte requests in flight with enough completion-buffer credit and then a third packet descriptor to absorb slot residence.

The 60 fps capture repeated a two-picture motion playlist for one minute. It produced 12,455,161 AV1 bytes, with 33.33 ms maximum delay from scheduled release and −1.35 ms of backlog change after the first two pictures. Libdav1d and libaom verified every picture of the 3,600-picture motion capture and the 1,800-picture grain capture against the independent reconstruction model. The bench restored the verified HEVC image after both native runs and reproduced its two-picture output hash.

## What makes the next rates possible

| Objective | FPGA change | Proof before raising the claim |
| --- | --- | --- |
| Sustained 4K grain to 1080p30 and an unpaced 40 fps capacity check | Qualify the fused path with three entropy lanes. Retain the verified three-slot scheduler as a way to keep ingress ahead of two active codec pictures if slot residence still limits cadence. | Run the same grain and ordinary controls on Geto. Measure per-stage occupancy, host-readable cadence, 100 ms playout misses, and exact AV1 reconstruction. Extend to the 18,000-picture gate once the short run meets 30 fps. |
| 4K60 input or two 4K30 inputs | Feed DDR's 256-bit compressed beats through the clock crossing and unpack up to two bytes per codec clock. Use the parallel row and column IDCT and four independent entropy workers. | Route the integrated pipeline with the wider transport. On Geto, measure 60 fps against the 246.6 MB/s grain load and a held-out motion clip with exact AV1 checks. |
| Two independent streams | Separate decoder slice state, encoder references and per-stream output credits. Share stateless transforms and scheduling as measured. | Test both stream cadences, coincident keyframes, stalled output and stream restart on the same image. |
| 4K120 | Feed four compressed bytes per codec clock for the same grain size and provision multiple reconstruction lanes with sufficient locality. Keep this as a sizing workload until the 60 fps route and quality gates are complete. | A 4.11 MB frame at 120 fps needs 493.2 MB/s. The stage budget is 1.667 million clocks at 200 MHz. A wider scaler alone leaves the codec work budget unchanged. |

The host transport needs sustained 246.6 MB/s with tail-latency margin. Geto's 128-byte payload configuration favors a credit-limited window of tagged 128-byte reads. Reserve storage for split completions before issuing each read, release bytes in packet order and retain output-fence checks. Verify enough ingress bandwidth for 60 fps before applying the three-slot projection, which used the faster ingress timestamps from the 256-byte model. Evaluate two and three descriptors at the resulting measured request rate. Use the smallest worker count that meets the stage budgets under grain and held-out motion. The stock decoder and matched-rate quality oracles remain the acceptance checks for each codec profile.
