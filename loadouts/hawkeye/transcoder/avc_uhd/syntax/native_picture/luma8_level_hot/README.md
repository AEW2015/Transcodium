# Local LUMA8 level context mirror

The opt-in overlay mirrors the original LUMA8 first-bin contexts 426–430 and continuation contexts 431–435. It adds **80 logical bits** of context state, MPS and validity across two banks. The mirror resets with the slice and takes only authoritative writes. The residual bridge still prefers a retiring same-index update and holds an accepted command when arithmetic stalls. [Chroma level control](../chroma_level_hot/README.md) · [Bridge handshake test](../map_hot_context/sony-au0-map-hot-context-directed.json)

Original VCL4 completes in **4,961,613 modeled cycles**, down **74,912** from the chroma level control. The replay preserves all 4,080 macroblocks, 1,566,720 stock I420 bytes, and 2,252,133 CABAC bits through positive termination at MB16079. The monitor checked 269,904 LUMA8 level requests across all ten indices. Registered reads fall from **74,805 to 10**. Three other cold observations use the retiring writeback. The mirror forwards 74,795 requests, and 117 fewer worker no-offer cycles account for the rest of the improvement. All other phase buckets match the control. [Exact result and attribution](sony-au0-luma8-level-hot-vcl4.json)

The slice remains **1,055,363 cycles** above the 32 Hz budget at an assumed 125 MHz. This mirror adds another selector to the shared response-to-next-command logic. A fitted clock reduction of roughly 1.5% would offset its modeled speed gain. The joined native run and independent source counts do not establish fitted timing or hardware throughput.

## Residual backpressure attribution

The simulation-only monitor partitions every one of **1,184,430** bridge-idle cycles with no worker request. Its block handshake categories count only cycles in this partition. Reconstruction readiness and the replay's intentional coefficient-acceptance gaps are separate inputs.

| Disjoint category | Clocks |
| --- | ---: |
| Coefficient block held by reconstruction and the test acceptance schedule | 274,212 |
| Coefficient block held by the test acceptance schedule alone | 161,500 |
| Coefficient block held by reconstruction alone | 93,341 |
| Valid coefficient block transfers that edge | 98,499 |
| Leaf level start or completed coefficient result without a block yet | 414,714 |
| Other leaf states with no valid block | 142,164 |

Of **367,553** held-block clocks involving reconstruction, **304,640** belong to chroma, mostly the I16 chroma owner. The reconstruction RTL accepts chroma only after its luma pixel stage retires and chroma prediction is ready. The next integration test should place a small tagged chroma coefficient FIFO at this boundary, starting with two 256-bit payload entries plus block index, terminal, error and ownership fields. Let entropy enqueue the next chroma block while the preceding luma pixels retire. Block acceptance, slice reset and fault recovery must preserve order and prevent a prior macroblock's queued data from reaching a later header. Measure occupancy, simultaneous retirement/refill, both reconstruction-ready and test-gap causes, exact pixels and all terminal states before considering a fitter. The 367,553 clocks measure blocked edges in the current schedule. They do not predict the realized gain of a bounded FIFO.

## Reproduction

Give the runner a fresh directory and the prior staged sources. It preserves the original three-cycle feeder and syntax gap schedule. The mirror and attribution monitor run together in one Verilator build.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_luma8_level_hot.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$LUMA8_LEVEL_HOT_VCL4" \
  --verilator "$VERILATOR" --sources "$CHROMA_LEVEL_HOT_VCL4" "$CHROMA_TURNOVER_VCL4" \
  "$CHROMA_HOT_VCL4" "$LUMA8_HOT_VCL4" "$LEVEL_HOT_VCL4" "$SIGN_FIRST_VCL4" \
  "$AU0_LUMA8_MAP_VCL4" "$AU0_HOT_CONTEXT_VCL4" "$AU0_MAP_TURNOVER" \
  "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
