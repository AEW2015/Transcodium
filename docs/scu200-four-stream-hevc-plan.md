# SCU200 four-stream ProRes-to-HEVC implementation plan

Deliver four independent 1920×1080 HEVC streams at 30 fps each on one SCU200. Qualify all four streams together for at least five minutes on the same routed image, using the agreed source envelope, bitrate and quality settings.

The starting point is the dual-engine ProRes frontend that already sustained four UHD inputs at 30 fps with AV1 output. The single-stream HEVC PCM image sustained 32 fps, and the two-byte writer passed a trace-driven cycle model. The current evidence qualifies those operating points individually. Record new simulation, implementation and board results with their image or source revision. [Baseline and width experiment](scu200-four-stream-hevc.md)

## Monday, December 14 handoff

Start by reviewing the critical CDC report entry in the result-fence FIFO for the repaired single-engine PCM image. The image meets setup and hold timing and still needs bench validation. The joined simulation reached 59.50 fps with two descriptors and byte-exact output.

Then begin tagged dual-engine dispatch with independent stream credits. Test simultaneous completions and a stalled output before the board run. Continue full-raster compressed HEVC using the low-delay P software control as the quality reference.

## Implementation status

- The two-byte PCM diagnostic is available as the single-engine `prores-hevc-full-pcm-wide` variant. The writer's exact 1080p stall test reduced cycles from 5,403,669 to 2,876,334. The packed result path passed directed tail, stall and reset checks, and XSim passed the scalar and paired CDC flush tests. Vivado validated the shell wiring.
- Joined XSim at 187.5/250 MHz produced three exact access units (9,449,565 bytes), three PCIe fences and 9,331,200 exact visible samples from each of FFmpeg and libde265. The first submit-to-publish interval was 32.115 ms. The worst later completion gap was 16.808 ms, or 59.497 modeled fps, with two descriptors, compared with 22.677 ms in the archived narrow replay. Modeled AXI data beats remained 456,749 packet reads and writes each, plus 291,600 raster reads and 293,760 writes across three pictures. Faster issue changes the overlap of competing clients. The remaining gap to 60 fps motivates checking descriptor residence and memory service before increasing width again.
- The single-engine PCM shell reached +0.015 ns setup and +0.010 ns hold at 187.5/250 MHz after post-route optimization and routing one remaining ProRes entropy net. The repaired checkpoint had zero routing errors, zero bus-skew violations and a packaged PDI. Utilization was 43,924 LUTs, 55,671 FFs, 103.5 BRAM36 tiles, zero URAM and 65 DSPs. One CDC-1 Critical report entry in the XPM result-fence FIFO remains for review before bench sign-off. The image has not run on the board. [Timing report](../boards/scu200/source/work/hevc-pcm-wide-route-repair/timing.rpt) · [CDC report](../boards/scu200/source/work/hevc-pcm-wide-route-repair/cdc.rpt)
- The current queued transport associates output with a single ordered producer and two physical descriptors. Dual-engine integration needs explicit result identity and per-stream credits through commit and host retirement. Verify that a blocked stream can hold a result without occupying the peer's producer or result slot. The current PCM result slot is 4 MiB. A zero-heavy full raster can expand beyond that after Annex B escaping. Prove a larger result bound for the PCM stress workload and account for stream-local aborts before expanding admission.
- The compressed viewport still emits 128×64. Overlapping raster reads, processing four source samples per cycle and pipelining edge reads reduced the slowest measured picture from 25,505 to 10,881 cycles. Registering the CABAC bin boundary brought the measured worst case to 10,874 cycles. The three access units remained byte-exact and stock-decoded correctly. Scaling those cycles by the number of 16×16 CTUs gives a rough 2.77 million-cycle estimate for the restricted DC-only work at 1080p. Full-raster buffering, expanded syntax, inter prediction and timing still require measurement.
- The retimed viewport routed out of context at 200 MHz with +0.452 ns setup and +0.044 ns hold slack. It used 1,822 LUTs, 4.5 BRAM36 tiles, zero URAM and 21 DSPs. Registering the syntax-to-CABAC boundary removed the previous −1.573 ns setup miss. Out-of-context I/O delay warnings and the complete-shell clock and CDC checks remain outside this result.
- The 120-picture Blackmagic x265 software comparison used a nominal 5 Mb/s, zero B pictures and zero lookahead. All-intra achieved 5.729 Mb/s with mean/p05 VMAF of 77.12/74.71. Low-delay P with one reference and a 60-picture GOP achieved 5.115 Mb/s and 93.24/91.79. The achieved bitrates differ. Use these as preliminary controls for selecting the hardware coding tools, then repeat at matched measured bitrate on held-out clips. [Netflix VMAF release](https://github.com/Netflix/vmaf/releases/tag/v3.0.0)
- The host receipt checker validates picture counts, order and 100 ms latency. The final qualification still needs independent decode, cadence, queue, quality and timing evidence from the same image.

## 1. Freeze the workload and establish observability

- Use the existing UHD Blackmagic ProRes 422 LT fixture as the byte-exact HEVC control. Use the four distinct UHD ProRes 422 Standard scenes and the 4.11 MB grain packets for cadence and contention tests. Give every job a stream ID, sequence number, PTS and reset epoch.
- Before delivery qualification, agree on supported ProRes profiles and input resolutions, output profile and bit depth, bitrate and overshoot, GOP and latency. Use the repository's provisional 5 Mb/s per stream as the initial compressed experiment target. [Delivery quality criteria](scu200-hardware-demo-plan.md#output-quality-gates)
- Instrument admission, decoder and scaler activity, row-cache waits, encode, result commit and host-visible fence. Track per-stream queue high-water marks, actual clocks, PCIe request credits and AXI read/write beats, burst lengths, response delays and partial writes.
- **Exit gate.** Reproduce the archived width and decode checks and obtain a single-stream reference with distinct timestamps for each observable phase. Record any counters the existing image cannot expose.

## 2. Integrate two frontends with a wider PCM diagnostic

- Implement a two-byte ready/valid path in the PCM writer and through the result CDC. Preserve Annex B escaping across beats, tail masks, capacity limits, backpressure and fence ordering. Update the sample selector and prefetch logic to supply both lanes. Consider four bytes only if measured stalls consume the two-byte margin.
- Join two wide ProRes decode and scale frontends to two PCM backends. Give each engine two logical streams. Keep independent input and output credits per stream and reserve FIFO space before issuing bursts. Start with three input and result reservations per stream, then size from measured residence and queue growth.
- Compare against the original writer under the same fixtures, modeled DDR contention and output stalls. Capture peer progress when one output is blocked. Report measured stage cycles, LPDDR demand and resource use. The test target is sustained service of at least 60 pictures/s per engine at its verified clock.
- **Exit gate.** Exact Annex B and 1080p decoded samples against the PCM control in queued RTL simulation. Successful full-shell route and short four-stream board run with bounded queues. Use this run to locate transport limits. PCM emits about 756 Mb/s per stream at 30 fps and serves as the diagnostic mode.

## 3. Qualify full-raster compressed HEVC

- Extend the Main-profile viewport encoder to full-raster intra prediction, transform and quantization, residual coding, reconstruction and legal picture syntax. Validate an all-intra configuration first. Evaluate low-delay P with one reference if required to meet the bitrate and quality gate.
- Measure worst-case cycles, CABAC bins and buffering on simultaneous scene changes. At 200 MHz, allow at most 3.333 million cycles per picture per engine for two engines at 60 fps each, including stalls. Require independent prediction, CABAC, reference and rate-control state for each stream. Evaluate any shared backend against its tighter 1.667 million-cycle aggregate budget.
- Record the routed LUT, BRAM, URAM and DSP costs and mixed-direction memory service. Compare compressed outputs against an independent 1080p Lanczos reference and a matched-bitrate, same-latency software HEVC control. The provisional quality gate is mean VMAF ≥85 and frame p05 ≥75 on each held-out clip, within five mean VMAF points of the software control at a measured bitrate within ±5% of the candidate.
- **Exit gate.** Two independent decoders accept the full-raster outputs in the expected display order at the agreed quality and bitrate. Simulation meets the stage and queue budgets using coincident worst-case pictures. Full-shell timing closes at the clocks programmed for the board run.

## 4. Verify recovery and run board acceptance

| Scenario | Required behavior |
| --- | --- |
| Four simultaneous starts and heavy pictures or scene changes | Correct first access unit on each stream, bounded queues and no cross-stream state. |
| Uneven input cadence and memory contention | Per-stream order, bounded backlog at the nominal rate and measured arbitration service. |
| One stalled output | Peer streams make progress, stalled-stream credits remain owned and upstream backpressure appears when its quota fills. |
| Reset with outstanding AXI and a partial output | Drain accepted AXI work before reuse, account for canceled jobs and start a new epoch with an independently decodable picture. |
| End-of-stream drain | Publish each pending result exactly once after its fence, then release all slots. |

Run these scenarios in RTL and repeat the relevant cases on the board. Check full-shell setup, hold, pulse width, bus skew, CDC and timing methodology at the actual operating clocks.

For the final run, offer four independent 30 fps streams for at least 300 seconds after startup. Require at least **9,000 ordered results per stream and 36,000 total**, zero dropped, duplicated or reordered pictures, zero overflows, no growing queues and zero misses against the 100 ms nominal playout budget. Independently decode all four outputs and check picture identity, dimensions, bitrate and agreed quality. Use RAM-backed or asynchronous capture and record the board revision, PDI hash, source hashes, clocks, timing, traffic and per-stream queue and latency statistics. The four-stream target is demonstrated when this run and the quality and timing checks pass on the same image.

Keep generated simulation and board evidence under `boards/scu200/source/work`. Save compact results and reproduction commands alongside the study.

## Reproduce the implementation checks

Run from `boards/scu200/source` with Verilator, Vivado 2026.2 and FFmpeg available as required by each command.

```sh
bash tests/run_hevc_pcm_wide.sh
bash tests/run_prores_avc_full_pcie.sh PACKET_DIR HEVC_ORACLE work/hevc-pcm-wide-check hevc-pcm-wide
bash tests/run_hevc_viewport.sh
bash tests/run_hevc_software_anchor.sh \
  work/full-throughput/continuous-blackmagic/fixture/reference.i420 \
  work/full-throughput/end-to-end-quality/lanczos.i420 work/hevc-x265-control
python3 -m unittest discover -s host/tests -p test_four_stream_receipt.py
```

Set `VMAF_BIN` to the Netflix CLI for software-control scores. For the board design, use the normal Vivado container setup and pass `prores-hevc-full-pcm-wide` to `vivado/run.sh prores wire` or `vivado/run.sh prores route`. This diagnostic uses one encoder and the existing two-descriptor queue. The four-stream qualification requires the later dual-engine shell and compressed backend.
