# Local chroma map context mirror

The opt-in overlay mirrors the 17 original chroma SIG indices **149–165** and 17 original LAST indices **210–226**. The ranges cover DC positions 0–2 and AC positions 0–13. Coded-block flags and chroma coefficient-level contexts keep their existing paths. The mirror stores **272 logical bits** of context state and validity in two independent arrays. It uses the same slice reset and authoritative updates as the earlier mirrors. The unchanged bridge still forwards a retiring same-index update and holds the captured state and MPS of an accepted command under backpressure. [LUMA8 mirror control](../luma8_map_hot/README.md) · [Bridge handshake test](../map_hot_context/sony-au0-map-hot-context-directed.json)

The current chroma map worker offers its next request on a separate edge after the response. The new mirror can issue that request's context on the accepted request edge, removing the registered lookup. It adds a range decode, two local reads and a shared hot-context input. The chroma request schedule remains single issue. Routing and shared context fan-in still require an Arria 10 timing check.

VCL4 completed in **5,284,081 cycles**, down **169,360** from the LUMA8 map mirror. The replay preserved all 4,080 macroblocks, 1,566,720 stock I420 bytes, 2,252,133 consumed CABAC bits and positive termination at MB16079 with range 262 and offset 263. It checked **203,350** chroma map reads across all 34 context indices. The 203,316 warm reads used the mirror and the 34 first uses kept the synchronous path. All other context class lookup counts matched the control. [Exact VCL4 replay and source hashes](sony-au0-chroma-map-hot-vcl4.json)

| Measured bridge edge | LUMA8 map mirror | Chroma map mirror | Saved |
| --- | ---: | ---: | ---: |
| Synchronous chroma SIG/LAST reads | 203,350 | 34 | 203,316 |
| Bridge idle with no worker offer | 1,076,610 | 1,110,566 | −33,956 |

The slice remains **1,377,831 cycles** over the 32 Hz budget at an assumed 125 MHz. The mirror's modeled gain would be offset by a fitted clock reduction of roughly 3.1% relative to the previous cut. Within chroma, separating request and response still costs turnover edges. The independent trace counts **170,059** adjacent chroma map successors whose addresses could be prepared before the retiring symbol, subject to response credit and exact last-coefficient handling. A separate future cut can measure that change against the now-warm banks. [Source successor counts](../issue_schedule/sony-au0-vcl4-issue-schedule.json)

## Reproduction

Use the exact LUMA8 mirror sources and the same pinned original vectors and independent stock raster. The runner checks both chroma read ranges against authoritative validity and state, compares the entire original slice and validates its terminal arithmetic state. It preserves the three-cycle feeder and syntax gap schedule.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_chroma_map_hot.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CHROMA_HOT_VCL4" \
  --verilator "$VERILATOR" --sources "$LUMA8_HOT_VCL4" "$LEVEL_HOT_VCL4" \
  "$SIGN_FIRST_VCL4" "$AU0_LUMA8_MAP_VCL4" "$AU0_HOT_CONTEXT_VCL4" \
  "$AU0_MAP_TURNOVER" "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
