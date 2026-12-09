# Chroma coefficient elastic queue

The opt-in native model puts a two-entry fallthrough queue at the entropy-to-reconstruction chroma boundary. Each entry carries the 256-bit coefficient payload, macroblock address, transform owner, block index, terminal flag and error flag. It uses **560 payload bits** plus occupancy and two one-bit indices. Empty ready traffic passes on the same edge. A full queue can retire its head and refill its tail together while keeping the older block first. The existing AV1 symbol FIFO has a fixed 16-bit interface and a registered output. This boundary uses a dedicated queue to retain the original empty-path timing and permit full retire/refill.

Luma retains its direct path. The reconstruction engine adopts the original macroblock header before any coefficient can enqueue. The previous-row neighbor owner advances from reconstructed pixel retirement, and the next header and successful slice status require the queue to be empty. The source acceptance edge remains the metadata-update edge. If a failed chroma tail arrives, it waits for earlier queued blocks and the original reconstruction acceptance aperture. Reset, slice restart, or the model's existing error reset clears queued contents. The existing test acceptance gate stays on both ingress and reconstruction dequeue. [Measured boundary attribution](../luma8_level_hot/README.md)

The exact RTL model includes a separate queue fixture for empty bypass, full backpressure, full retire/refill, stable held payload, flush priority over simultaneous requests, and an error-tagged value before and after the flush. The native monitor checks all enqueued and retired bundles, verifies their order, and rejects a new header or successful completion while a block is still queued. Original VCL4 must also match the stock-reconstructed raster and per-macroblock CABAC state. The directed queue fixtures exercise the reset and error apertures with synthetic payloads.

The original native VCL4 replay completes in **4,914,629 modeled clocks**, saving **46,984** against the direct-path control. It matches all **4,080 macroblocks**, **1,566,720 stock I420 bytes** and **2,252,133 CABAC bits**, through positive termination at MB16079 with range 262 and offset 263. All **40,800** chroma coefficient blocks retire in order. The queue accepts 16,749 before reconstruction is ready, uses 14,923 empty bypasses, and retires and refills a full queue on 7,812 clocks. [Exact native and directed result](sony-au0-chroma-elastic-vcl4.json)

| Measured category | Direct path | Chroma queue | Saved |
| --- | ---: | ---: | ---: |
| Worker no-offer | 1,184,430 | 972,890 | 211,540 |
| Outside residual processing | 403,037 | 567,593 | −164,556 |

The queue moves the block acceptance edge upstream, while the next macroblock still depends on reconstruction and neighbor retirement. Its measured outside-residual offset limits the total improvement. The model remains **1,008,379 clocks** over the 32 Hz slot at an assumed 125 MHz. The ready/refill path and the wide coefficient mux require fitted timing analysis. Physical throughput for this variant remains unmeasured.

## Reproduction

The runner stages the source-pinned native model and the two-entry queue. Give it a fresh directory and the prior source inventories. It retains the original three-cycle feeder and syntax gaps and compiles the sample replay and directed queue fixture in one worker.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_chroma_elastic.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CHROMA_ELASTIC_VCL4" \
  --verilator "$VERILATOR" --sources "$LUMA8_LEVEL_HOT_VCL4" "$CHROMA_LEVEL_HOT_VCL4" \
  "$CHROMA_TURNOVER_VCL4" "$CHROMA_HOT_VCL4" "$LUMA8_HOT_VCL4" "$LEVEL_HOT_VCL4" \
  "$SIGN_FIRST_VCL4" "$AU0_LUMA8_MAP_VCL4" "$AU0_HOT_CONTEXT_VCL4" \
  "$AU0_MAP_TURNOVER" "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
