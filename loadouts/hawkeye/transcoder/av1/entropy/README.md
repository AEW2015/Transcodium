# AV1 coefficient entropy events

`av1_coeff_events.sv` takes the nonempty transform block from the square DCT_DCT scan and emits the events that enter AV1 tile entropy coding. The consumer accepts the transform-block skip and any required transform-type symbols before accepting this module's first event. The module then emits the EOB flag and offset, reverse-scan magnitudes, and forward-scan signs and Golomb extensions. DC sign uses the supplied neighbor-derived context. Luma/chroma and the size of the module select the downstream CDF bank.

| `symbol_kind` | Event |
| --- | --- |
| 0 | EOB flag |
| 1 | EOB offset high bit |
| 2 | Base level at EOB |
| 3 | Base level |
| 4 | Repeated base-range symbol |
| 5 | Context-coded DC sign |
| 6 | Equiprobable bypass bit |

Connect the scan block and coefficient channels by their ready/valid names. Supply the plane class and the DC sign context with the block header. A zero EOB emits no events. The completion channel fences all accepted events and holds status through backpressure. A scan or metadata error invalidates the block. If a malformed coefficient is detected after earlier events were emitted, discard the affected tile and reset the tile entropy state. The coefficient interface expects natural `(x, y)` coordinates in AV1 scan order. A libaom scan array entry addresses its transposed coefficient buffer at `x * SIZE + y`.

The module uses five synchronous copies of a 4-bit context-neighbor magnitude memory and a signed nonzero stack for the forward sign pass. On the reverse pass, each stencil neighbor within the active EOB has already been written. Coordinates beyond the active EOB get zero, so a new block does not require a RAM clear. The reverse path can accept the next coefficient on the cycle when the previous coefficient's last magnitude event is accepted.

## Verification

The Verilator test calls libaom's actual `av1_write_coeffs_txb` and compares its CDF table identities, contexts, alphabets, and bypass values with the RTL events. It exercises size 16 and 32, both plane classes, all DC sign contexts, EOB class boundaries, signed input extremes, stalls, invalid block recovery and reset with a pending event.

```sh
entropy=loadouts/hawkeye/transcoder/av1/entropy
python3 "$entropy/test_av1_coeff_events.py" "$AOM_SOURCE" "$AOM_BUILD"
```

Pass `--camera-coefficients "$CACHE"` to add the first 128 checked Blackmagic FDCT blocks of each size from the [existing camera FDCT cache](../quality/README.md). The reference fixture uses qindex 100 and retains 20×20 luma or 10×10 chroma frequencies. The checked run matched 117,248 events per pass across both sizes. Event counts and clocks cover the block scheduler with a modeled ready sink. [Verification receipt](coeff-events-result.json)

The spatial prototype keeps three reverse-scan diagonals in the context store. The fixed stencil only addresses the previous two diagonals, so the oldest bank can be reused as soon as the scan crosses into the next diagonal. The existing EOB bounds mask unfilled entries. Both the full-grid and three-diagonal implementations match the same 492 blocks and 117,248 events in each stall setting, with identical cycle counts. The experiment has RTL evidence and is separate from the integrated timing candidate. [Diagonal-memory receipt](context-diagonals-result.json)

```sh
python3 "$entropy/stage_av1_context_diagonals.py" "$entropy/av1_coeff_events.sv" "$DIAGONAL_RTL"
python3 "$entropy/test_av1_coeff_events.py" "$AOM_SOURCE" "$AOM_BUILD" \
  --events-source "$DIAGONAL_RTL" --camera-coefficients "$CACHE"
```

## Tile-local CDFs and range coding

`av1_coeff_cdf.sv` initializes on `tile_init_valid && tile_init_ready` with the frame base qindex and the tile's CDF-update enable. The fresh tile gets libaom's default coefficient distributions for qindex 0–20, 21–60, 61–120 or 121–255. The bank follows a single tile. When a token transfers to the range writer, its CDF updates if enabled, with same-row forwarding to a concurrent successor. Coefficient CDFs are indexed by size and plane except for the DC sign CDF shared across sizes and the transform-block skip CDF shared across planes. The CDF module also accepts kind 7 for transform-block skip using the caller's context from 0 to 12. Invalid kind metadata raises `tile_error` and suppresses the outgoing token.

`av1_coeff_tile_writer.sv` joins the CDFs with the HawkEye P1 AV1 range-writer RTL. The caller fences a complete sequence of coefficient events before asserting `tile_finish_valid`. The wrapper drains tile bytes through its output handshake, then accepts another tile. A tile error requires reset. The wrapper covers coefficient syntax and tile byte output. Frame and OBU headers, transform-type and mode syntax, and frame-context inheritance remain outside this stage.

```sh
python3 "$entropy/test_av1_coeff_tile_writer.py" "$AOM_SOURCE" "$AOM_BUILD" \
  --camera-coefficients "$CACHE"
```

The end-to-end test compares every writer endpoint with libaom `update_cdf` and every emitted tile byte with libaom's arithmetic writer. It exercises the four initialization buckets, disabled adaptation, saturation at 32 updates, immediate row reuse, writer and byte backpressure, reset and tile fences. Twelve tiles matched **83,258 endpoints and 17,254 bytes** per pass, including four coefficient-only tiles with Blackmagic-derived 32×32 and 16×16 blocks. The command checks the default ROM against libaom. Use `--regenerate-defaults` to regenerate it from the configured libaom source and library. [Range coding verification receipt](coeff-tile-writer-result.json) · [libaom license](../quality/LICENSE.libaom)

The small coefficient seed ROM candidate uses a synchronous read for the **1,088 48-bit seed rows** at the existing register boundary. The test compares the candidate and original CDF handshakes, error state and valid endpoints every cycle. Using the staged q118 range writer, all **83,258** events and **17,254** output bytes matched libaom in both stall patterns, taking **428,255** cycles without injected stalls and **436,893** with them. Arria 10 memory inference and routed timing remain open. [Seed ROM simulation receipt](coeff-cdf-seed-rom-result.json)

```sh
python3 "$entropy/test_av1_coeff_tile_writer.py" "$AOM_SOURCE" "$AOM_BUILD" \
  --camera-coefficients "$CACHE" --jobs 1 --compare-small-seed-rom \
  --range-writer "$Q118_WIDE_PROFILE/model-project/codec-rtl/av1_tile_range_writer.sv"
```

For an exported coefficient stream, encode one reference tile with the standalone libaom oracle. Use one whitespace-delimited input line per event in the form `S kind size32 chroma context value alphabet`. The output includes the expected endpoint pairs and a final `D` record carrying the byte count and hexadecimal tile bytes.

```sh
cc -std=c99 -O2 -I "$AOM_SOURCE" -I "$AOM_BUILD" "$entropy/av1_coeff_cdf_ref.c" \
  "$AOM_BUILD/libaom.a" -lm -pthread -o "$ORACLE"
"$ORACLE" events "$BASE_QINDEX" "$UPDATE_ENABLE" "$EVENTS"
```

Quartus Prime Pro 26.3 completed standalone analysis and elaboration for the coefficient writer on HawkEye's `10AX048E4F29E3SG` with zero errors or warnings. The elaboration recorded 15,352 bits of mutable CDF storage and 262,144 bits of range-byte storage. Routed timing and physical board performance require the integration build. [Elaboration receipt](coeff-tile-writer-elaboration.json)

The Blackmagic rate probe compares closed-loop reconstruction quality and coefficient payload at qindex 120 and 124. [Rate diagnostic and reproduction](rate/README.md)
## Joined camera coefficient tile

`av1_dc_coeff_tile.sv` joins the 32×32 luma and 16×16 chroma transforms, quantizer, scan, transform-block skip, coefficient scheduler and adaptive range writer. It accepts one completed transform block at a time in caller-supplied tile order. A block retains its plane and context metadata until both reconstructed pixels and coefficient events retire. The tile writer flushes only after the last block has drained into it. The caller supplies reconstructed borders, mode and context metadata, and frame/tile headers.

The Blackmagic simulation checks four selected 32×32 regions per source picture from the verified P1 FPGA scaler surface. Each region sends one luma and two chroma blocks with unavailable borders and caller-supplied contexts. The test matched 36,864 reconstructed pixels, 11,146 coefficient events and 1,383 range-coded bytes against libaom. Output bytes contain coefficient syntax and are kept in private scratch. [Joined simulation and elaboration receipt](../../../../../benchmarks/hawkeye/blackmagic-av1-entropy-bridge.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/entropy/test_av1_dc_coeff_tile.py "$SCALER_NV12" "$RUN" \
  --libaom-source "$AOM" --libaom "$AOM_BUILD/libaom.a"
```

`av1_two_tile_obu.sv` computes the low-overhead frame OBU length, inserts the first tile's little-endian length field and drains the two finished tiles. The frame producer supplies the aligned AV1 prefix before the first tile length. The assembler fences invalid declarations and tile lengths and reports completion separately from its byte stream. The test rebuilds real camera frame OBUs from the [trace-driven range replay](../scan/README.md#blackmagic-lossy-range-writer-simulation), along with length-boundary and malformed cases.

```sh
python3 loadouts/hawkeye/transcoder/av1/scan/test_av1_two_tile_obu.py --range-replay "$REPLAY"
```
