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

## Dual 4K60 ingress budget

The standalone PCIe benchmark sustained 7.122 GB/s H2C and 6.942 GB/s C2H on separate 64 MiB transfers. It allows up to 16 concurrent 512-byte reads and validates the incoming test pattern at the requester. The codec ingress writes compressed bytes to LPDDR and publishes each packet to the codec only after DDR acknowledges the writes. Its shared requester serves one DMA command at a time, and its receive state machine drains one 128-byte PCIe read before issuing the next. Two queued picture descriptors can overlap ingress with codec work while host reads still run serially. [Bulk requester RTL](../boards/scu200/source/vivado/pcie/rtl/lite_dma.sv#L167) · [Queued requester](../boards/scu200/source/rtl/common/queued_packet_requester.sv#L48) · [Codec receive state machine](../boards/scu200/source/rtl/common/pcie_packet_dma_rx128.sv#L141)

| Two UHD inputs at 60 fps each | Compressed ingress | Full 128-byte reads/s | Outstanding reads at 0.83 µs/read |
| --- | ---: | ---: | ---: |
| Two *Tears of Steel* streams | 250 MB/s | 1.95 million | 2 |
| One motion and one grain stream | 371 MB/s | 2.90 million | 3 |
| Two grain streams | 493 MB/s | 3.85 million | 4 |

The window estimate divides the measured grain ingress interval by the number of 128-byte requests. It assumes the same effective service time as the serialized path. Benchmark 4 and 8 outstanding reads with a target of at least 600 MB/s sustained into LPDDR for the two-grain workload. The DDR path must concurrently read the staged input back, so the two-grain case moves approximately 986 MB/s of compressed input across the LPDDR interfaces before overhead. The measured AV1 profile returns only about 0.55 MB/s of output for two grain streams at 60 fps. Measure completion turnaround, DDR write acknowledgments and packet-ready cadence together.

Carry over the bulk DMA's credit and completion handling while retaining the codec's packet ownership and output fences. Associate each request tag with a descriptor, stream and byte offset, and reserve space for all completions before issuing. Write each packet's bytes in order and publish it after DDR acknowledges the writes. Verify split and out-of-order completions, odd tails, egress fences and drain on reset with both streams active. The 128-byte cap accommodates Geto's configured endpoint payload size.

The single-core 128-byte image was retested on Geto at PCIe Gen4 ×4. Offering 120 fps to this image stresses the transport at the packet rate of two 60 fps streams through one ordered codec context.

| Source fixture | Offered fps | Captured pictures | Native steady fps | Ingress rate while active |
| --- | ---: | ---: | ---: | ---: |
| *Tears of Steel* | 60 | 600 | 60.007 | 160.3 MB/s |
| *Tears of Steel* | 120 | 240 | 64.657 | 160.3 MB/s |
| Grain | 120 | 240 | 37.117 | 157.4 MB/s |

The paced 60 fps control had zero misses at the 100 ms playout deadline. Steady backlog grew by 1.690 s on motion and 4.410 s on grain under overload. The final two slots spent about 94% of ingress waiting for the first completion beat of each read. The requester and DDR packet receiver reported zero wait cycles at their respective ready interfaces in those samples. Libdav1d and libaom matched all 1,080 outputs to the independent model. The HEVC restore completed the retained two-picture control with its expected output hash.

The same samples counted about 70 PCIe-user clock cycles waiting per LPDDR write response. At 250 MHz, the current serial four-beat writer would have a ceiling of about 460 MB/s if that response time persists after the PCIe reads are overlapped. Include a larger DDR write burst or multiple outstanding write responses in the 600 MB/s test.

## Dual-codec simulation

The dual packed top instantiates two of the existing four-worker ProRes-to-1080p AV1 pipelines. Each takes its own compressed stream and keeps independent AV1 reference history and backpressure. One 200 MHz core needs about 2.97 million cycles per grain picture in a continuous replay. A single core would have only 1.67 million cycles per picture at 120 aggregate fps.

The regression releases each playlist at 60 fps with a phase offset between ports and independently generated output stalls. It checks a two-frame-period latency limit and steady cadence, then checks exact output bytes and reconstruction with libdav1d and libaom. The test starts at the packed codec input so it measures codec throughput independently of the shared DMA and DDR paths.

| Verilator replay at 200 MHz | Pictures per port | Steady fps by port | Maximum release-to-output latency by port |
| --- | ---: | ---: | ---: |
| *Tears of Steel* and grain | 6 | 59.994 / 59.992 | 17.26 / 18.58 ms |
| Grain on both ports | 12 | 59.997 / 59.997 | 18.58 / 18.58 ms |

All 36 outputs listed matched the independent reference and passed both stock decoders. Each port emitted one keyframe followed by inter frames. Cadence measurements exclude the first picture and use the second and final output completion cycles. Both runs replayed existing two-picture fixtures.

Prepare fixtures with `tests/prepare_capture.py prores`, then run the replay and optional route from a Vivado-enabled shell with Verilator and FFmpeg available. [Fixture preparation](../boards/scu200/source/tests/prepare_capture.py)

```sh
cd boards/scu200/source
tests/run_prores_stripe_dual.sh /path/to/motion-fixture /path/to/grain-fixture
SCU200_DUAL_REPEATS=6 tests/run_prores_stripe_dual.sh /path/to/grain-fixture /path/to/grain-fixture

source_dir=$PWD
mkdir -p work/prores-dual-route
(
    cd work/prores-dual-route
    vivado -mode batch -nojournal -source "$source_dir/tests/route_prores_stripe.tcl" \
        -tclargs prores_transcode_stripe_dual 4 1
)
```

Vivado 2026.2 routed the two packed codecs out of context at 200 MHz on `xcsu200p-sbva1024-2-e`. The design used 24,044 LUTs, 22,279 FFs, 103 BRAM tiles and 138 DSPs. Setup slack was +0.030 ns, hold slack was +0.014 ns, and there were zero pulse-width violations or routing errors. The out-of-context clock has no board clock-buffer location, so the report covers the isolated codec clock constraints.

Replacing the one packed codec in the measured board image with the routed pair gives an initial budget of about 50,100 LUTs, 59,700 FFs, 163 of 192 BRAM tiles, and 142 DSPs. This estimate leaves about 29 BRAM tiles for integration and request buffering. The dual image still needs two independently owned descriptor queues, a shared tagged requester, and complete board routing and validation.

## Alternating-stream board diagnostic

The `prores-stripe-dual` build sends alternating input packets to two codec contexts and returns results in submission order. It uses the existing two-slot host queue and 128-byte DMA engine. The fixed schedule gives each codec its own AV1 reference and lets the same driver exercise both contexts. Each new capture starts at stream 0. A transport reset resets both contexts.

```sh
cd boards/scu200/source
tests/run_prores_packed_pcie.sh /path/to/prepared-stream-0 /path/to/prepared-stream-1
vivado/run.sh prores route prores-stripe-dual
python3 tests/prores_interleaved.py prepare /path/to/prepared-stream-0 /path/to/prepared-stream-1 work/two-streams
# After programming the diagnostic image and binding the ProRes driver
python3 host/capture.py "$SCU200_CODEC_DEVICE" work/two-streams/input.bin \
    work/two-streams/manifest.json work/two-stream-capture --frames 240 --pace-fps 60
python3 tests/prores_interleaved.py verify work/two-streams work/two-stream-verification \
    --capture work/two-stream-capture
```

The capture pace is aggregate. A 60 fps setting offers 30 fps per stream, and a 120 fps setting offers 60 fps per stream. The verifier splits the returned AV1 by the packet schedule, checks exact bytes and stock reconstruction, and reports each stream's host-observed cadence and release-to-completion latency.

XSim passed the cold-link check and replayed two motion and two grain pictures using 128-byte requests, modeled 177-cycle host responses, the two packet descriptors, the DDR packet store and the vendor clock-crossing FIFOs. All four DMA fences completed and the 26,408 returned AV1 bytes matched the independent model. Both stock decoders verified the two separate streams. The model moved no decoded picture surfaces through DDR.

The Geto diagnostic image `3d50f0b1f2f040ec0b3edd27a22ac87e378c658e3d61e7ce0686f7b2d7db4271` trained at PCIe Gen4 ×4 and met 200 MHz with +0.001 ns setup and +0.010 ns hold slack after post-route optimization. The full image used 50,116 LUTs, 59,698 FFs, 163 BRAM tiles and 142 DSPs. Geto returned four exact motion and grain outputs in the smoke test and passed both decoders for the full set of 1,564 captured pictures. The HEVC rollback matched its retained output hash.

| Input pair | Offered fps per stream | Pictures per stream | Steady fps by stream | 100 ms misses by stream |
| --- | ---: | ---: | ---: | ---: |
| Two copies of *Tears of Steel* | 30 | 300 | 29.997 / 29.999 | 0 / 0 |
| Motion and grain | 20 | 120 | 19.999 / 19.999 | 0 / 0 |
| Two copies of *Tears of Steel* | 60 | 120 | 31.797 / 31.779 | 115 / 115 |
| Motion and grain | 60 | 120 | 21.561 / 21.560 | 117 / 118 |
| Grain on both inputs | 60 | 120 | 18.059 / 18.086 | 118 / 119 |

## Tagged DMA for dual 4K60

The `prores-stripe-dual-dma` candidate reserves eight completion buffers before issuing eight client-tagged 128-byte reads. It releases the bytes by request order and retains the AV1 output fence under a separate tag. The packet writer groups up to sixteen 256-bit beats per AXI write burst. The receiver regressions use four and eight credits and check reversed completion order, a straddled beat spanning two tags, corrupt completion drain, a 4 KiB boundary, and an odd tail. The existing packet-store regression checks the wider DDR bursts at aligned and unaligned page offsets.

The eight-credit XSim run verified the same 26,408 AV1 bytes and four output fences as the diagnostic, with all eight tags in flight. The modeled DMA delivered the first 2.08 MB picture to codec admission in about 1.66 ms. In the serial feed, the second codec started about 14.1 ms after the first codec. The tagged-read change exposes the serial codec feed and the two-job limit.

The eight-credit sequential board implementation reported −0.371 ns of setup slack and +0.004 ns of hold slack. Its longest paths ran from the ProRes bit reservoir into the adaptive codebook registers. At 250 MHz, the packet-store tail mask and the hard endpoint's completion enables also missed setup. The four-credit striped build shortens the adaptive codebook update, registers the incoming completion beat before routing by tag, and prepares the DDR tail mask at burst issue. The DDR change passed single-beat, four-beat and 16-beat tests, including jobs that begin near a 4 KiB boundary.

```sh
cd boards/scu200/source
SCU200_PACKED_PCIE_READ_WINDOW=8 tests/run_prores_packed_pcie.sh /path/to/stream-0 /path/to/stream-1
vivado/run.sh prores route prores-stripe-dual-dma
```

The `prores-stripe-dual-striped` candidate places two pictures in a single DMA job and alternates 32-byte chunks between the two decoder FIFOs. Each FIFO holds 512 packed beats. The cores consume their frames concurrently, and the two-slot driver can hold four pictures in flight. The AV1 results return in source order with one completion fence per pair. In the eight-credit XSim model, striping reduced submission-to-fence latency for the first motion pair from 33.4 ms to 19.4 ms. The four-credit implementation used for the board candidate retained a 15.34 ms worst steady pair interval across four DMA jobs, equivalent to 65.18 fps per stream. All eight pictures matched the independent reconstruction with both stock decoders.

The 2.08 MB *Tears of Steel* and 1.62 MB *Boat* pair exposes the cost of feeding two different clips through one ordered read stream. Equal chunk scheduling reached 49.83 fps per stream in the model. Scheduling chunks in proportion to compressed packet lengths improved it to 56.80 fps with 512-beat FIFOs, 58.03 fps with 1,024 beats, and 60.41 fps with 2,048 beats. In the 1,024-beat run, the selected FIFO blocked the common input for 12.05 million codec cycles while the other FIFO could accept almost every one of those cycles. Independent reads of the two compressed picture ranges would allow the decoder with room in its FIFO to keep receiving data. The first board candidate keeps 512-beat FIFOs and uses 112 BRAM tiles in the two-codec out-of-context synthesis. Increasing FIFO depth consumes more of the remaining device BRAM.

```sh
cd boards/scu200/source
SCU200_PACKED_PCIE_READ_WINDOW=4 SCU200_PACKED_PCIE_STRIPE_PAIRS=1 \
    SCU200_PACKED_PCIE_WEIGHTED_STRIPES=1 \
    tests/run_prores_packed_pcie.sh /path/to/stream-0 /path/to/stream-1
vivado/run.sh prores route prores-stripe-dual-striped
python3 tests/prores_interleaved.py prepare /path/to/stream-0 /path/to/stream-1 \
    work/striped-playlist --stripe-pairs --weighted-stripes --level-41
# After programming the striped image and binding the ProRes driver
python3 host/capture.py "$SCU200_CODEC_DEVICE" work/striped-playlist/input.bin \
    work/striped-playlist/manifest.json work/striped-capture --frames 720 --pace-fps 60
python3 tests/prores_interleaved.py verify work/striped-playlist work/striped-verification \
    --capture work/striped-capture --minimum-fps 59.95
```

For pairs, the capture frame count and pacing refer to DMA jobs. A 60-job/s run offers 60 fps to each stream. Each pair must fit in one 4 MiB input slot, including its 32-byte header and alignment padding. Host-side chunk preparation rearranges compressed bytes. Use `prepare --pictures 4` with four or more source pictures in each fixture to replay a longer sequence.

The dual 4K60 hardware gate is a 120 fps aggregate replay with two separately verified output histories. Record each stream's completion cadence, 100 ms playout misses and backlog after startup. Use the ordinary motion packets for the initial gate and record the grain workload separately. The serial diagnostic feeds one packet at a time at up to two compressed bytes per 200 MHz clock. Two grain streams at 60 fps need about 493 MB/s and exceed both that 400 MB/s feed and the pair format's 4 MiB slot.

The dual striped source now signals AV1 Level 4.1 for 1080p60. The first routed image below signaled Level 4.0, and its two 60 fps outputs decoded successfully in both stock decoders. At 60 fps each 1080p output carries 124,416,000 luma samples per second, above Level 4.0's 70,778,880 limit. Level 4.1 permits 141,557,760. The four-stream build runs at 30 fps per output and uses Level 4.0. [AV1 Annex A](https://aomediacodec.github.io/av1-spec/#levels)

### Geto results at two streams

The four-credit image passed setup, hold and pulse-width checks after post-route physical optimization. It used 55,643 LUTs, 61,939 FFs, 172 of 192 BRAM tiles and 142 DSPs. Whole-image setup slack rounded to 0.000 ns with zero failing endpoints. Hold slack was +0.001 ns. The 200 MHz codec clock domain had +0.105 ns of setup slack. The PDI SHA-256 is `ac4ffc8d5318a0387e8eeb83384c3369dcefbf04f973d93da8fd3173128ebd91`.

| UHD ProRes inputs | Paired jobs offered per second | Pictures per stream | Steady fps per stream | Peak release-to-completion | 100 ms misses per stream |
| --- | ---: | ---: | ---: | ---: | ---: |
| Phase-shifted *Tears of Steel* | Unpaced | 240 | 70.85 | — | — |
| Phase-shifted *Tears of Steel* | 60 | 720 | 59.999 | 28.02 ms | 0 |
| Phase-shifted *Tears of Steel* | 60 | 3,600 | 60.000 | 28.58 ms | 0 |
| *Tears of Steel* and *Boat*, equal stripes | 60 | 720 | 53.049 | 1,600.25 ms | 688 |
| *Tears of Steel* and *Boat*, weighted stripes | 60 | 720 | 60.010 | 28.87 ms | 0 |
| Two UHD crops of four consecutive *Boat* pictures | 60 | 720 | 60.004 | 27.13 ms | 0 |

All captures matched the independent reconstruction byte for byte and decoded to the expected pictures in libdav1d and libaom. The one-minute motion run processed about 250 MB/s of compressed PCIe input and used 6.29 CPU-seconds on the host for replay and capture. Its steady backlog changed by −0.13 ms. The host prepared the compressed stripe layout before timing. The FPGA performed ProRes decode, 2:1 downscale, and restricted 1080p AV1 encode. The installed read-only counter helper accepts write bursts of one or four beats and rejected this image's 16-beat header. The measured rates and latencies use native DMA-fenced completions. The bench restored HEVC and reproduced its retained output hash.

With live weighted packing, the same FPGA image passed 720 paired jobs at each of 64, 68, and 70 fps per stream with zero 100 ms misses and exact stock decode on every picture. Two distinct *Boat* and *FoodMarket* inputs also passed 3,600 paired jobs at 60 fps with 29.30 ms peak latency. A grain fixture with joined jobs of 4.094–4.107 MB passed at 60 fps with 28.61 ms peak latency and reached 70.78 fps per stream unpaced. The 30-minute motion replay matched all 216,000 pictures to the model and averaged 60.000 fps. Both stock decoders checked the first 120 pictures per stream. The host recorded a 166 ms delay between a successful reap and completion of the output write, and 35 paired jobs missed the 100 ms deadline around that event.

The Level 4.1 image passed the RAM-backed 30-minute run with distinct *Boat* and *FoodMarket* inputs. It sustained 60.000 fps per stream with a 30.98 ms peak and zero 100 ms misses. All 1,275,525,000 AV1 bytes matched the model for 216,000 pictures. Both stock decoders checked the first 120 pictures per stream. Its longest observed output-write interval was 0.183 ms. The 200 MHz image used 55,666 LUTs, 61,939 FFs, 172 BRAM tiles and 142 DSPs. Whole-image setup slack rounded to 0.000 ns with zero failing endpoints, hold slack was +0.010 ns, and the codec domain had +0.087 ns setup slack. The PDI SHA-256 is `260f167de7b3c1d65097116c74ee9aa800ea23a2f37e7b547cc9f2e9d994082a`.

On the same distinct inputs, 2,400 paired jobs at each of 64, 66, and 68 fps sustained their offered rates with zero 100 ms misses. At a 70 fps offer the pair sustained 69.69 fps, gained 152.31 ms of backlog, and peaked at 180.34 ms release-to-completion. Both stock decoders verified all pictures at every offered rate. The 70 fps run is a throughput stress test above the signaled level's display sample rate.

The dual 60 fps endurance run submitted 396.06 GB of compressed DMA payload, about 220.0 MB/s. The five-minute four-stream run submitted 51.60 GB, about 172.0 MB/s. These rates exclude PCIe protocol overhead. Both leave substantial link bandwidth compared with the standalone 7.122 GB/s host-to-card measurement. For these workloads the shared feeder and codec rates limit throughput. [Standalone DMA evidence](../boards/scu200/README.md#platform-and-block-experiments)

## Four 4K30 streams

Four 4K30 streams have the same aggregate frame rate as two 4K60 streams. Four copies of the current codec would need about 206 BRAM tiles before the board logic. The `prores-stripe-four` variant alternates two pairs through the same two physical codec pipelines. Each encoder has two LAST banks and a shared trial bank. It swaps its active LAST bank at frame commit and advances to the other stream only after the last encoded byte transfers. The host supplies pairs in fixed order `(0, 1), (2, 3)` at a total of 60 jobs per second. Each stream therefore receives 30 pictures per second and retains an independent AV1 history.

XSim verified four paired jobs totaling 51,065 AV1 bytes. Both stock decoders matched all eight pictures across the four histories. Consecutive completions for the two motion streams were 29.486 ms apart. For the two *Boat* streams they were 29.302 ms apart. The two-codec synthesis used 24,641 LUTs, 22,519 FFs, 115 BRAM tiles and 138 DSPs. The second LAST history per codec added three BRAM tiles across both physical codec pipelines.

```sh
cd boards/scu200/source
SCU200_PACKED_PCIE_READ_WINDOW=4 SCU200_PACKED_PCIE_STRIPE_PAIRS=1 \
    SCU200_PACKED_PCIE_WEIGHTED_STRIPES=1 \
    tests/run_prores_packed_pcie.sh /path/to/stream-0 /path/to/stream-1 \
        /path/to/stream-2 /path/to/stream-3
vivado/run.sh prores route prores-stripe-four
python3 tests/prores_interleaved.py prepare /path/to/stream-0 /path/to/stream-1 \
    /path/to/stream-2 /path/to/stream-3 work/four-playlist --stripe-pairs --weighted-stripes
# After programming the four-stream image and binding the ProRes driver
python3 host/capture.py "$SCU200_CODEC_DEVICE" work/four-playlist/input.bin \
    work/four-playlist/manifest.json work/four-capture --frames 720 --pace-fps 60
python3 tests/prores_interleaved.py verify work/four-playlist work/four-verification \
    --capture work/four-capture --minimum-fps 29.95
```

### Geto results at four streams

The four-stream image used 55,685 LUTs, 61,951 FFs, 175 BRAM tiles and 142 DSPs. Setup and hold slack were +0.011 ns and +0.002 ns, with zero failing pulse-width endpoints. The 200 MHz codec domain had +0.101 ns setup slack. The PDI SHA-256 is `ecd5205a8a3a4316a06bed41a4d341352d2b6a702f6a53b028b0a25a710d56b6`.

| Inputs | Jobs offered per second | Pictures per stream | Steady fps per stream | Peak release-to-completion | 100 ms misses |
| --- | ---: | ---: | ---: | ---: | ---: |
| Motion pair and *Boat* crop pair | Unpaced | 120 | 35.415 | — | — |
| Motion pair and *Boat* crop pair | 60 | 360 | 30.000–30.001 | 27.63 ms | 0 |
| Motion pair and *Boat* crop pair | 60 | 1,800 | 30.000 | 27.59 ms | 0 |
| Two weighted *Tears of Steel* and *Boat* pairs | 60 | 360 | 29.999–30.002 | 29.39 ms | 0 |
| Four distinct UHD scenes | 60 | 360 | 30.005 | 28.25 ms | 0 |
| Four distinct UHD scenes | 60 | 9,000 | 30.000 | 29.05 ms | 0 |

Both stock decoders and the independent AV1 model verified all four output histories in these runs. The one-minute run used 6.14 CPU-seconds of host replay and capture time. Its steady backlog changed by −0.03 ms. The five-minute distinct-scene run used 27.41 CPU-seconds and yielded 36,000 verified pictures. The bench repeated the HEVC restore smoke test after the replay suite.

### Stripe pairs during capture

The native packer writes the weighted format directly into the driver's submission buffer. It matched all 24 jobs of the extended four-scene fixture against the offline Python packer. On Geto the 3.73 MB job took a median of 0.28 ms to pack in the C helper. On the same 3.70 MB mixed-clip pair, the Python and C packers took 26.09 ms and 0.25 ms respectively. The FPGA receives the same layout in both replay modes.

In the paced live-packing hardware replay, all four streams held 30 fps with a peak release-to-completion delay of 28.44 ms. The host used 1.29 CPU-seconds over 720 paired jobs, and both stock decoders verified all 1,440 pictures.

In the first one-hour live-packing run, all 2,251,836,000 captured AV1 bytes matched the software reference for 432,000 pictures. Libdav1d and libaom verified the first 120 pictures of each stream. All four streams averaged 30.000 fps and returned to their original cadence after a host-observed stall. The largest completion gap was 1.374 seconds while the corresponding FPGA counter measured 32.07 ms. About 3,400 pictures per stream missed the 100 ms deadline, so the run failed the deadline gate. The host used 382.56 CPU-seconds in 3,600 seconds.

The RAM-backed repeat sustained 30.000 fps per stream for the full hour, with peaks of 30.26 ms and 31.63 ms for the two pairs and zero 100 ms misses. The largest completion gap was 21.39 ms. All 432,000 pictures matched the same 2,251,836,000 AV1 bytes, and both stock decoders verified the first 120 pictures of each stream. The host used 413.79 CPU-seconds in 3,600 seconds. [Multi-stream capture receipts](../benchmarks/scu200/multistream-captures.json)

The four distinct scenes peaked at 30.57 fps per stream unpaced. Offering 32 or 34 fps resulted in growing backlog at the same completion rate. The 35.42 fps unpaced result above used different streams. The harder four-scene replay leaves about 1.9% throughput margin at the 30 fps target.

Re-pairing the same scenes on the same image moved the unpaced rate to 30.50 fps for *Boat* with *DinnerScene* and 31.09 fps for *Boat* with *RollerCoaster*. At a 32 fps offer, these groupings grew about 547 ms and 325 ms of backlog respectively. Every picture in the pairing sweep matched the reference and both stock decoders.

Pairing *Boat* with *RollerCoaster* and *FoodMarket* with *DinnerScene* held 30.5 fps per stream for five minutes and 31 fps for one minute. The runs returned 36,600 and 7,440 exact pictures with 29.88 ms and 28.64 ms peak latency respectively. Both had zero 100 ms misses. Libdav1d and libaom verified the first 120 pictures of each stream in both runs. The one-minute test used 6.40 host CPU-seconds.

Giving each decoder its own input and output in RTL simulation yielded about 69.8–70.0 fps per physical codec on the same four clips with all three pairings. The per-stream equivalent is about 35 fps with two reference contexts per codec. Every output matched the independent model and both stock decoders. The simulation excludes PCIe, DDR and shared packet scheduling. The gap to the measured 30.57 fps per stream gives an upper bound for improvements to the shared transport path.

A paired DDR reader prototype reserves room in each decoder's 64-beat input FIFO before issuing a shared 16-beat AXI read. It finished one port while the other was stalled and passed page-boundary, read-error, cancel, and reuse tests. Connected to both physical codec engines in Verilator, it retained 34.97–35.00 fps per stream-equivalent under two modeled DDR service schedules and matched all 24 pictures in each run. Those tests begin with compressed packets already in memory. The existing board image still uses the striped feeder and spends nine BRAM tiles on its two 512-beat codec FIFOs.

With 32-beat FIFOs, the independent reader routed out of context at 200 MHz using 1,147 LUTs, 350 registers, zero BRAM and zero DSPs. Setup slack was +1.491 ns and hold slack was +0.048 ns. The result sizes the reader and its distributed FIFOs alone.

An experimental shell stores the two pictures contiguously, fences the packet writes, then passes their ranges across the codec clock boundary. In a matched PCIe pin simulation, the worst steady paired-job interval dropped from 17.860 ms to 16.227 ms. The two alternating pairs completed at 33.98 and 33.44 fps per stream across the four simulated jobs. All 50,154 AV1 bytes matched across the eight pictures and both stock decoders verified them. The reset test held the queue offline until the accepted 16-beat AXI read drained. The complete Vivado route and board replay are separate gates.

The first full route used 56,714 LUTs, 63,920 registers, 166 BRAM tiles and 142 DSPs. It recovered all nine BRAM tiles from the striped image. Setup missed by 0.257 ns with 181 failing endpoints, while hold passed at +0.005 ns. At the worst endpoint, the 200 MHz ProRes entropy path ran from a bit-reservoir register through the VLC and adaptive codebook lookup to the next level-codebook register. Routing accounted for 3.45 ns of its 5.21 ns data path delay.

Two post-route optimization passes reduced the setup miss to 0.117 ns across 152 endpoints. Hold passed at +0.002 ns. The ProRes level-codebook feedback remained the longest path, with a reservoir-to-reservoir update within 2 ps of it. Both paths need timing closure for the independent feeder's board trial.

A direct level-codebook lookup matched all 16 input classes and the full progressive ProRes regression, including error recovery. The isolated decoder route used 1,039 LUTs versus 1,050 for the control, with unchanged register count. Overall setup slack improved from +0.601 to +0.708 ns. On the particular reservoir-to-codebook path, logic delay fell by 0.083 ns and routing delay grew by 0.228 ns. Closing the full image therefore still depends on placement and both entropy feedback paths.

Reducing the independent reader to 32 beats per FIFO preserved the modeled rate and exact output on the slower DDR schedule. At 16 beats, it still produced 34.95–34.98 fps per stream-equivalent. Doubling the decoder lane count from four to eight did not raise throughput on this workload. Each UHD 4:2:2 picture sends 2,073,600 eight-sample beats through the reconstruction output. That port alone has a theoretical ceiling of 96.45 pictures per second at 200 MHz. A 120 fps per-engine target needs a wider output port or a higher clock, in addition to sufficient decode and encode capacity.

```sh
cd boards/scu200/source
mkdir -p work
cc -std=c11 -O3 -fPIC -shared host/prores_pack.c -o work/prores_pack.so
python3 tests/prores_interleaved.py prepare /path/to/stream-0 /path/to/stream-1 \
    /path/to/stream-2 /path/to/stream-3 work/four-sequential --pair-batches
python3 host/capture.py "$SCU200_CODEC_DEVICE" work/four-sequential/input.bin \
    work/four-sequential/manifest.json work/four-live --frames 720 --pace-fps 60 \
    --pack-prores-pairs work/prores_pack.so
python3 tests/prores_interleaved.py verify work/four-sequential work/four-live-verification \
    --capture work/four-live
```

For a long capture, `verify --stock-prefix 120` compares every AV1 byte against the model and stock-decodes the first 120 pictures of each stream. Adding `--minimum-fps` checks the steady rate on every stream and requires zero 100 ms deadline misses. The verification JSON records the decode and cadence results separately.

Add `--observe-host` to record when the enqueue ioctl returns, when the successful reap ioctl begins, and when the AV1 write starts and returns. The FPGA cycle counter and those timestamps help locate delays in a paced capture. A RAM-backed output directory removes filesystem writeback from the timed run. For disk captures, `--writer-queue 128` allows one background writer to absorb up to 128 pending completions in order. The capture waits when the buffer fills and reports write errors without marking the run complete.

With that writer queue, a 20-minute disk-backed run held 30 fps on all four streams with a 30.60 ms peak and zero 100 ms misses. All 144,000 pictures matched the model across 750,612,000 AV1 bytes. Libdav1d and libaom verified the first 120 pictures per stream.

A controlled comparison paused one output write for 1.4 seconds. With synchronous writes, the FPGA's next user-observed completion arrived 1.40 seconds later and 539 paired jobs missed the 100 ms deadline. With the 128-job queue, the same writer pause produced zero misses and a 29.04 ms peak from release to DMA completion. Both captures returned identical AV1 bytes. This test isolates a blocked output writer from delays that affect the entire host.

### Four distinct UHD scenes

The extended replay uses twelve consecutive 60 fps pictures each from *Boat*, *FoodMarket*, *DinnerScene*, and *RollerCoaster*. Preparation crops 128 columns from each side and encodes ProRes 422 Standard with eight macroblocks per slice. The selected FFmpeg ProRes qscales are 10, 8, 8, and 8 in the same order. The two weighted pairs alternate across 24 jobs of 2,054,784–3,731,008 bytes. [Netflix Open Content, CC BY 4.0](https://opencontent.netflix.com/) · [Xiph 4K test media](https://media.xiph.org/video/derf/#4k)

The first twelve software-reference AV1 pictures from each scene decoded as expected with both stock decoders. Compared with the stock-decoded and downscaled ProRes pictures, the restricted AV1 output measured these quality scores.

| Scene | Average PSNR | All-plane SSIM | VMAF v0.6.1 |
| --- | ---: | ---: | ---: |
| *Boat* | 19.83 dB | 0.507 | 1.94 |
| *FoodMarket* | 25.66 dB | 0.751 | 3.63 |
| *DinnerScene* | 33.29 dB | 0.928 | 0.00 |
| *RollerCoaster* | 28.03 dB | 0.913 | 0.00 |

The encoder uses one reconstructed color per 32×32 luma block. Detailed scenes such as *Boat* lose fine texture at this profile's measured throughput. The *Boat* reference scored 99.79 VMAF against itself using the same model and frame count.

[SCU200 video quality acceptance](scu200-video-quality.md) defines the per-clip measurements and proposed criteria for a watchable hardware demo.

On 120 pictures made by repeating the twelve-picture *Boat* clip, the restricted stream used 566,140 bytes and scored 2.08 VMAF. A stock libaom realtime encode of the same inputs used 561,352 bytes and scored 62.28 VMAF. Both used the same downscaled reference and VMAF model.

A luma-only transform model estimated the reconstruction error from the discarded energy of an orthonormal 32×32 DCT. It used the visible 1,056 rows that form whole transform blocks, with unquantized coefficients. The smaller DC mode used one mean per 16×16 block over the same pixels.

| Scene | 32×32 DC | DC plus one selected axis | 16×16 DC | First 4×4 DCT coefficients | First 8×8 DCT coefficients |
| --- | ---: | ---: | ---: | ---: | ---: |
| *Boat* | 18.19 dB | 19.72 dB | 19.99 dB | 23.10 dB | 27.39 dB |
| *FoodMarket* | 23.92 dB | 25.80 dB | 26.01 dB | 30.24 dB | 35.39 dB |
| *DinnerScene* | 31.59 dB | 34.20 dB | 34.28 dB | 39.54 dB | 43.82 dB |
| *RollerCoaster* | 26.46 dB | 28.86 dB | 29.12 dB | 34.76 dB | 40.68 dB |

A separate reconstruction rounded and clipped the retained DCT samples back to 8-bit luma and retained the source chroma. Scoring the resulting full pictures showed how many coefficients the quality target may need.

| Scene | 32×32 DC | 16×16 DC | First 4×4 DCT coefficients | First 8×8 DCT coefficients |
| --- | ---: | ---: | ---: | ---: |
| *Boat* | 1.94 | 0.01 | 7.23 | 69.71 |
| *FoodMarket* | 3.63 | 3.23 | 22.87 | 84.16 |
| *DinnerScene* | 0.00 | 11.11 | 47.28 | 86.52 |
| *RollerCoaster* | 0.00 | 0.00 | 30.08 | 81.79 |

These VMAF results measure the unquantized reconstruction. With 64 luma coefficients per block, each physical pipeline would have 7.83 million coefficient positions per second at 1080p60. A full picture of 14-bit coefficients would occupy at least 50 BRAM tiles per pipeline. The four-stream image leaves 17 tiles available. A streaming separable transform, tile-local storage and early coefficient pruning are the next sizing hypotheses for a richer AV1 encode.

An isolated RTL transform uses parallel horizontal MACs and reuses the vertical MACs for eight frequency rows. Its fixed-point simulation matched all 1,536 coefficients across 24 tiles, including stalls, extreme input levels and reset during a tile. The continuous run took 25,032 clocks through the last coefficient. At a target clock of 200 MHz, that corresponds to about 10.64 ms for 2,040 tiles. The measurement starts at raster-ordered tile samples. Integration needs to map the downscaler's sample order to that tile stream and feed the resulting coefficients into the AV1 quantization and entropy path.

The scaler's actual write order had up to eight unfinished horizontal sums and 60 unfinished tiles per codec in the four-stream pin simulation. At peak, collecting the unfinished tiles as pixels would hold 46,332 luma samples, at least 11 BRAM tiles per codec. A coordinate-driven transform accumulates horizontal sums as four-pixel groups arrive and keeps vertical partial sums by tile column. Replaying 42,240 groups from the first two tile rows and the cropped bottom row matched all 11,520 coefficients against independent 2D sums. The transform accepted the recorded arrival cadence without backpressure and finished 52 clocks after the final input group. These are standalone transform results.

The coordinate-driven transform routed out of context at 200 MHz on the SCU200 part. It used 1,081 LUTs, 1,688 registers, five BRAM tiles, and 24 DSPs, with +1.058 ns setup and +0.029 ns hold slack. Two such blocks would take ten of the four-stream image's 17 free BRAM tiles before the additional encode stages.

A software AV1 syntax model coded the 8×8 low-frequency luma coefficients in 32×32 blocks with DC chroma and intra prediction. Libdav1d and libaom matched every reconstructed pixel across the twelve measured *Boat* pictures. At a 60 fps equivalent bitrate, quantizer indices 104, 160, and 200 produced 68.13, 62.82, and 51.22 VMAF at 38.40, 25.64, and 17.17 Mb/s. These rates include all-key frames and the current restricted chroma coding.

One *Boat* picture at quantizer index 160 also decoded exactly with two independent 960×1080 AV1 tiles. Replaying its commands through two existing range-coder RTL instances matched both tile byte streams. The larger tile took 1,178,414 clocks through finalization, or 5.89 ms at 200 MHz, and used 28,949 bytes of a 32 KiB tile buffer. The other tile used 24,413 bytes. The transform and range-coding measurements cover their respective stages. The quality path still requires quantization, reconstructed predictor edges, tile framing and integration with the streaming ProRes decoder.

Both decoders matched the two-tile software model across 144 pictures from the four scenes at qindex 160, 200, and 225. The table shows two settings. Bitrate assumes playback at 60 fps.

| Scene | VMAF at q160 | Mb/s at q160 | Largest tile at q160 | VMAF at q200 | Mb/s at q200 |
| --- | ---: | ---: | ---: | ---: | ---: |
| *Boat* | 62.82 | 25.65 | 29,254 B | 51.23 | 17.18 |
| *FoodMarket* | 73.50 | 12.72 | 14,186 B | 59.02 | 6.92 |
| *DinnerScene* | 78.37 | 3.61 | 4,531 B | 68.69 | 2.24 |
| *RollerCoaster* | 75.34 | 5.09 | 7,560 B | 66.52 | 3.23 |

The routed four-stream shell currently spends 35 BRAM tiles across both flat-color encoders, including their tile stores and prediction state. Replacing those two encoders with two coordinate transforms and four 32 KiB tile stores gives a first budget of about 182 of 192 BRAM tiles. That leaves ten for coefficient ordering, predictor edges, and integration. A fixed tile buffer also needs a coded-size bound or a defined overflow path. The 28,949-byte measurement applies to the tested picture.

Intra DC prediction needs the sums of the reconstructed top and left edges. A folded inverse transform computes the right and bottom sums for the next blocks, including the 24 visible rows of the cropped bottom blocks. The pruned arithmetic matched 241,664 reference edge pixels from libaom across 4,096 directed and randomized coefficient cases. The folded RTL then matched both sums for all 128 test blocks under output backpressure, within 1,244 cycles for complete blocks and 1,368 for cropped blocks. One 1080p60 pipeline has about 1,634 clocks per block at 200 MHz. This removes the need to store reconstructed luma pixels for this intra mode.

The folded edge predictor routed out of context at 200 MHz using 8,012 LUTs, 2,385 registers, eight DSPs and zero BRAM. Setup and hold slack were +0.291 ns and +0.030 ns. The quantizer prototype also passed 131,056 coefficient checks at AV1 qindex 160 and 200. At either setting, the projected AC values fit in signed eight-bit levels. Storing quantized AC instead of 14-bit transform outputs reduces coefficient buffer width before entropy scheduling.

In the four-scene pin simulation, the tile availability trace produced at most 103 queued tiles in a schedule with one shared predictor and two entropy lanes per codec. A simple two-row circular address map collided with live entries. A four-row map had no collisions on the eight traced pictures. A directory can map those four rows to a smaller pool of 128 tile entries occupying 8 KiB of coefficient data at eight bits per coefficient.

The 128-tile RTL pool replayed all eight traced pictures with no producer stalls and a peak of 103 resident tiles. A second model used each block's costs from the range coder, including carry propagation. The eight-DSP predictor kept peak occupancy at 112 tiles with 96 extra clocks per block for integration. The six-DSP version reached 163 tiles at the same overhead and fit within 128 tiles at 32 extra clocks. A contrast-enhanced *Boat* picture needed a 34,375-byte tile at q160 and 24,329 bytes at q200. A 32 KiB tile store therefore needs an enforced size bound for this mode.

| Routed standalone component at 200 MHz | LUTs | Registers | BRAM tiles | DSPs | Setup slack | Hold slack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Coordinate transform, low 8×8 coefficients | 1,081 | 1,688 | 5 | 24 | +1.058 ns | +0.029 ns |
| Signed AC quantizer | 165 | 105 | 0 | 8 | +1.795 ns | +0.053 ns |
| Inverse-transform edge sums, eight DSPs | 8,012 | 2,385 | 0 | 8 | +0.291 ns | +0.030 ns |
| Inverse-transform edge sums, six DSPs | 6,332 | 2,359 | 0 | 6 | +0.645 ns | +0.043 ns |
| 128-tile coefficient pool | 739 | 321 | 2 | 0 | +1.553 ns | +0.029 ns |
| Two-tile AV1 framer | 176 | 86 | 0 | 0 | +3.134 ns | +0.044 ns |

The measured two pools add four BRAM tiles to the 182-tile estimate, leaving six before remaining chroma and framing state. The independent DDR reader is a possible separate source of BRAM savings. An integrated route is needed to confirm both the budget and timing.

A separate tile writer trial packs eight coded bytes into each memory word to use the part's 64 UltraRAM blocks. The 64 KiB byte-addressed design preserved the normal read cycle and used byte enables for carry updates. The block-RAM and packed models returned the same 64,912 tile bytes and cycle counts on the contrast stress frame, including a carry crossing an eight-byte word boundary. Both stock AV1 decoders matched the full software-model reconstruction. [AMD UltraRAM organization and byte write enables](https://docs.amd.com/r/en-US/ug901-vivado-synthesis/Description-of-the-UltraRAM-Primitive)

The existing result slot holds 192 KiB for both encoded pictures and their OBU headers. A two-tile framer enforces half of that capacity per picture. Its RTL rejected empty or oversize tile sets and matched the q160 and q200 contrast frames, including under backpressure. A pair of the measured q160 contrast frames would use 129,880 bytes with framing.

Connecting two packed-memory entropy writers directly to that framer produced all 64,940 bytes of the q160 frame in 1,507,031 clocks, or 7.54 ms at 200 MHz, with periodic egress stalls. Libdav1d and libaom each matched the software reconstruction. XSim reproduced the same result using the vendor UltraRAM macro. The test starts with the entropy symbol commands, so its time covers arithmetic coding, carry updates, and packet framing.

At 64 KiB, the ordinary writer used 16 BRAM tiles. The explicit UltraRAM version routed at 200 MHz out of context with 756 LUTs, 440 registers, two DSPs, two UltraRAM blocks and zero BRAM tiles. Setup slack was +0.710 ns and hold slack was +0.051 ns. The first inference experiment used 8,192 distributed-RAM LUTs at this capacity, which motivated the explicit XPM macro.

Four of the 64 KiB writers would use eight UltraRAM blocks across the two physical codec pipelines. Replacing the 35 BRAM tiles of the flat-color encoders and adding the measured transform and coefficient pools gives a partial budget of 154 of 192 BRAM tiles. This budget omits the remaining chroma, predictor-control and integration costs. It identifies room for a joined quality-path route at 200 MHz.
