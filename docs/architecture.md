# Architecture and algorithm options

A loadout is a boundary for both correctness and performance. Record the exact input profile, level and tool subset, output syntax, picture geometry, bit depth, color metadata, frame order, stream count, latency target, quality target and bitrate. A format name alone leaves too many hardware decisions open.

## Codec stages

| Stage | Algorithm options | Hardware decision |
| --- | --- | --- |
| Ingress and parse | Access-unit assembly, byte alignment, NAL or OBU handling, slice and tile headers, length checks | Share packet movement and bounds checks. Keep each codec's parser, state transitions and syntax accounting separate. |
| Entropy | ProRes run/level VLC with adaptive codebooks, AVC CAVLC or CABAC, HEVC CABAC, AV1 multi-symbol range coding with CDFs | Prefix/bit-buffer utilities can share an interface. Context packing, renormalization, carry behavior, termination and concurrency are codec-specific. Measure worst-case symbols per frame and arithmetic dependency stalls. |
| Transforms | ProRes 8×8 DCT-family reconstruction, AVC integer transforms, HEVC variable-size integer transforms, AV1 DCT/ADST/identity and other permitted combinations | Reuse pipelined butterfly, transpose and multiply/accumulate concepts. Keep fixed-point coefficients, rounding, clipping and scan order explicit. |
| Quantization | Fixed quantizer, per-picture or per-block control, quantization matrices, rate–distortion-based mode choice | Lookup and multiply/shift pipelines can share a structure. Choose widths with exact inverse reconstruction and bound overflow across supported bit depths. |
| Intra coding | Neighbor samples, DC/planar/directional modes, smaller partitions, codec-specific chroma predictors | Store top and left edges close to the block. Track dependencies across tile and slice boundaries. Start with a few modes and measure the quality gain per extra cycle. |
| Inter coding | Diamond or hierarchical integer search, SAD/SATD scoring, fractional refinement, one or more reconstructed references | Cache overlapped windows, evaluate candidates in lanes and bound memory traffic. Keep interpolation taps, edge extension, MV precision and frame lifetime codec-specific. Decode uses the signaled motion and reference state. |
| Loop filters | AVC and HEVC deblocking, HEVC SAO, AV1 deblocking, CDEF and restoration | Share reusable stencil and line-buffer patterns. Verify exact filter order, edge conditions and reference updates for each codec. |
| Scaling and color | 2:1 box filter, separable bilinear or polyphase resampling, chroma siting conversion, RGB/YUV matrix and range mapping | Use banked line buffers and independent luma/chroma phases. Consider anti-aliasing for downsampling and test range, odd boundaries and chroma placement. Treat HDR tone mapping as a separate operation. |
| Frame store | Tiled or pitched surfaces, strip cache, direct scaler-to-encoder streaming, reference retention | Emit useful bursts, bound outstanding requests and align split points. Isolate reference and entropy state for each independent stream. |
| Bitstream output | FIFO, tile/slice assembly, reserved lengths, bounds checks, output fencing | Allow for AV1 range-coder carry to update preceding bytes. Check output capacity before DMA and fence once all bytes and status are committed. |

ProRes is a useful first codec because its intra-frame and slice structure lets the team distribute work without inter-picture motion or reference scheduling. ProRes 4444 adds separate chroma and alpha handling. Begin with 422 Standard and document geometry, quantization and high-bit-depth rounding before expanding profiles. [Codec specifications and papers](references.md)

## Fit and throughput

At 200 MHz, a 30/60/120 FPS stream has 6.667/3.333/1.667 million cycles per frame at every fully overlapped stage. For 2:1 UHD to HD at 30 FPS, the input and output luma rates are 248.832 and 62.208 million pixels/s. A one-sample-per-cycle UHD path at that clock falls short, even before chroma, blanking or backpressure. Use packed input and account for the lane ratio at every boundary.

Tightly packed 8-bit NV12 occupies 12.4416 MB per UHD surface and 3.1104 MB per HD surface. At 30 FPS, writing and reading both once takes 933.12 MB/s. Double that for two such streams before adding reference traffic, compressed buffers, pitch padding, arbitration and burst inefficiency. The simple estimate is useful for sizing, with hardware service latency and directional counters required for sign-off.

1. Measure cycles, initiation interval, symbols and burst service for each stage. Track worst frames alongside averages.
2. Fuse spatial stages when streaming keeps the intermediate surface on chip. Reserve full surfaces for dependencies requiring random access or frame reuse.
3. Balance LUTs, carry chains and DSPs against BRAM/URAM ports. Evaluate device-specific MAC packing, cascade depths, shift registers, FIFO widths and native RAM placement with routed reports.
4. Include the hard or soft memory controller, PCIe, clocks, resets, CDC, queue and debug logic in the integrated budget. On larger devices, test NoC, hardened video engines or AI Engines as distinct implementations with their own evidence.
5. Compare compile-time variants first. Add runtime controls where they fit the same bounded datapath. Measure full-image or partial reconfiguration, memory/state handoff and downtime on the targeted board before choosing a switching design.

### Results that affect the next implementation

| Decision | Evidence | What to measure on the next target |
| --- | --- | --- |
| Pair short ProRes run and level codes | The paired path saved 4.06% of coefficient cycles on the archived continuous input. Its single-seed Agilex 5 standalone fit reached 106.83 MHz versus 109.40 MHz for the control. [Kernel and replay](../codecs/prores/README.md) | Compare elapsed time at each routed clock on the same high-detail clips. Count pair hits and fallback codes. |
| Forward the returning HEVC reference word | The unit test saved 2,775 cycles for the same 2,783 AXI reads. It checks address order, clipped samples, downstream stalls and canceled refills. [Runnable reference reader](../codecs/hevc/reference-window/README.md) | Measure the AXI data-to-result timing path and the change in P-picture reconstruction time. |
| Keep frequent HEVC fractional phases resident | The Agilex 5 can compute adjacent luma sums using the two columns of one tensor block. Three resident fractional phases reduce weight reloads on mixed-phase traffic. [Scalar and tensor regressions](../rtl/vendor/agilex5/README.md) | Compare useful outputs per cycle, DSP occupancy, reload cycles and reference traffic on the real phase trace. |

For the selectable HawkEye transcode routes, the partial-reconfiguration design can keep PCIe, memory controllers, SFP+ clocking and the control interface static. Place the selected decoder, scaler and encoder in one region. Two streams can share that persona if their reference pictures, entropy state, ownership and timestamps remain independent. Test a switch after draining both streams and outstanding memory responses, then check a fresh random-access input and first output keyframe. Report interruption time separately from active processing rate.

## Software boundary

Linux owns discovery, DMA mapping, queue lifetimes, timestamps, drain, reset, cancellation and container handling. The device performs decode, pixel processing and encode in a compressed-to-compressed loadout. Host reference codecs serve bring-up and independent verification. FFmpeg integration should expose a versioned capability contract containing legal modes, buffers, errors, telemetry and operating limits. Ethernet video streaming and embedded control can reuse the job model. Boards may expose AXI4 for memory, AXI4-Lite for controls and AXI4-Stream for data, or adapt to Avalon equivalents.

## Qualification and benchmarking

```mermaid
flowchart LR
    A["Declare loadout and fixtures"] --> B["Independent software oracle"]
    B --> C["RTL regression and decoded reconstruction"]
    C --> D["Full-shell place and route"]
    D --> E["Board smoke and long replay"]
    E --> F["Quality, power, cadence and cost"]
    F --> G["Compare against loadout targets"]
```

- **Function.** Give the decoder stock-encoded input, compare decoded and scaled planes independently, and decode the produced bytes with stock software. Compare the decoded output with the encoder reconstruction for conformance, then compare it with the scaled source for quality. Preserve deterministic vectors and add real-footage holdouts, loss/error, drain, and restart tests.
- **Performance.** Record per-stream FPS, pixels per second and p50/p95/p99 latency, with start and end boundaries stated. The current SCU200 sustained gate is 18,000 pictures per 30 FPS mode. Publish warm-up, drain, queue growth, misses and drops, measured PCIe and memory traffic, and host CPU time separately from reference verification.
- **Quality.** Fix crop, matrix, range, pixel alignment and cadence. Measure achieved bitrate, PSNR, SSIM and VMAF version/model against a declared software encoder across low motion, high motion, detail, cut, grain and chroma cases.
- **Implementation.** Capture part, tools, IP and source revisions, clocks, CDC and pulse-width checks, setup and hold, LUT/ALM, FF, DSP and each RAM type. Distinguish OOC from integrated routing. Report measured loaded and idle watts, frames per joule and cost per qualified stream. Keep estimates and rail/wall measurements labeled with their boundaries.
- **Design-space exploration.** Run software and RTL sweeps first. Route a small set of candidates with deterministic inputs and pin the selected build. Use AI to propose code, retrieve device resources and analyze results, then verify each candidate with independent oracles and instrumentation.
