# AV1 coefficient scan and end-of-block symbols

`av1_coeff_scan.sv` takes the natural-frequency output of the transform and quantizer four levels at a time. It checks raster ordering and the block's last transfer, then presents the end of block as a count. After the header handshake, a nonempty block emits levels in reverse DCT_DCT scan order from that position to DC, including zeros between nonzero levels. Coefficient transfer can sustain one level per cycle once started. Both outputs hold stable under backpressure. This instance buffers one block and uses four synchronous memory banks. Use `SIZE=16` or `SIZE=32`.

`av1_eob_symbols.sv` accepts the count from a successful scan header after the caller schedules the transform-block skip symbol and any required transform type. Count zero emits no symbols. For a nonempty block it emits the EOB flag, the context-coded high offset bit and the remaining bypass bits in bitstream order. The symbol kinds are flag, extra, bypass and invalid in order from 0 to 3. The caller selects the CDF by symbol kind, size, luma/chroma flag and context. It owns coefficient contexts, CDF updates and tile range coding.

`av1_coeff_context.sv` calculates the square DCT base and base-range contexts from the five forward neighbors in raster coordinates. Supply nonnegative neighbor magnitudes clipped to 15. The module zeroes neighbors outside the block. The outputs include the base symbol, base-range residual and Golomb value. The caller owns the schedule for multilevel symbols, coefficient signs and Golomb bits.

The Icarus test checks the full scan against libaom 3.8.2 for both sizes, including malformed block recovery, empty blocks, signed limits and stalls. RTL ports use natural x/y coordinates. libaom stores its coefficient array at `x*SIZE+y`, so the oracle converts its scan addresses to the RTL orientation. The two sizes transferred 6,367 coefficients and 22,028 EOB symbols across the directed cases. With the compiled C reference, it also compares 19,749 coefficient context and magnitude cases.

Quartus 26.3 passed standalone analysis and elaboration for both sizes of all three components and the intra DC predictor on the HawkEye Arria 10 target. [Elaboration receipt](../../../../../benchmarks/hawkeye/blackmagic-av1-component-elaboration.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/scan/test_av1_coeff_scan.py "$AOM" --libaom-build "$AOM_BUILD"
```

`av1_dc_scanned_block.sv` sends the quantizer's levels to the scan and its dequantized levels to inverse reconstruction. Each branch retires a group independently, with the quantizer holding the group until both branches have accepted it. The camera `--closed-loop --scan` test checks the scan order and signed levels against libaom and verifies the reconstructed pixel surface. The `--entropy` configuration, documented in the [transform replay](../quality/README.md), also checks the emitted coefficient events.

Run the block timing probe with a single 125 MHz codec clock and virtual data pins. These projects measure placement, utilization and timing of the selected block. The HawkEye board image has its own top-level pin, DDR, PCIe and clock constraints.

The first routed 16×16 and 32×32 probes missed 125 MHz setup by 3.934 ns and 4.578 ns on the scan end-of-block rank. Registering the rank calculation moved the worst 16×16 setup path into the transform butterfly and reduced the miss to 2.692 ns. The constant butterfly operands then reduced the 32×32 synthesis count from 56,535 to 47,972 combinational ALUTs. The current changes still need routed timing in the complete persona. [Fit and synthesis study](../../../../../benchmarks/hawkeye/blackmagic-av1-block-timing-study.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/scan/prepare_arria10_fit.py "$PROJECT" --size 32
cd "$PROJECT"
quartus_syn av1_dc_scanned_block
quartus_fit av1_dc_scanned_block
quartus_sta av1_dc_scanned_block
```

## Blackmagic lossy range-writer simulation

The replay encodes the P1 scaler's original-camera surface as a 1920×1080 all-key stream at CQ 28 with two tiles and 32×32 partitions. The software encoder supplies symbol CDF endpoints and frame headers. The exact HawkEye P1 range-writer RTL uses a 32 KiB buffer and drains each tile before starting the next. The harness compares each tile byte-for-byte and uses the emitted bytes to rebuild the OBU capture. The scorer checks both stock decoders. The 60-picture replay measured 91.19 mean VMAF and 90.71 at the fifth percentile. [Quality and rate receipt](../../../../../benchmarks/hawkeye/blackmagic-lt-1080-av1-quality-study.json) · [Original ProRes decoder and scaler RTL capture](../../../../../benchmarks/hawkeye/blackmagic-lt-1080-scaler-60-rtl.json)

Set `SCALER_I420` to the already-scaled 1080p surface in planar I420. Use the first 60 original pictures with no frame repeats. Supply an unmodified Ubuntu `aom_3.8.2.orig.tar.gz` source archive and choose new private scratch directories. Keep generated token and picture data with the private capture. The 60-picture scorer exits with a failed duration check under `--qualify` and writes the scores and both decoder hashes.

```sh
blocks=loadouts/hawkeye/transcoder/av1/scan
python3 "$blocks/build_range_trace_reference.py" "$AOM_ARCHIVE" "$REFERENCE_BUILD"
python3 "$blocks/replay_lossy_range.py" "$SCALER_I420" "$REPLAY" \
  --aomenc "$REFERENCE_BUILD/build/aomenc" --pictures 60
python3 loadouts/hawkeye/tests/score_av1_capture.py "$REPLAY/rtl.obu" "$SCALER_I420" \
  --ffmpeg "$FFMPEG" --ffprobe "$FFPROBE" --qualify \
  --max-elementary-bps 16000000 --max-packet-bytes 65536 --max-gop-frames 1 > "$REPLAY/score.json"
```
