# Local chroma level context mirror

The opt-in overlay mirrors nine chroma DC level context IDs **257–265** and ten AC IDs **266–275**. A DC block has at most four marked coefficients. Its level history therefore cannot reach the fourth greater-than-one continuation increment. The original software arithmetic replay exercised all 19 IDs and counted 219,562 requests across this family. The local banks hold **152 logical bits** of committed state, MPS and validity. The earlier chroma SIG/LAST mirrors and map turnover keep their exact RTL. [Control replay](../chroma_map_turnover/README.md)

The two banks clear validity at local slice reset and fill from successful authoritative writes. The unchanged bridge continues to prefer the retiring same-index update and retains an accepted arithmetic command across command backpressure. The native monitor compares each accepted local read to the authoritative initialized bit and context state. The previous bridge test exercises its held command and writeback ordering. [Bridge handshake test](../map_hot_context/sony-au0-map-hot-context-directed.json)

VCL4 completes in **5,036,525 modeled cycles**, down **91,208** from the chroma map turnover control. The replay matched all 4,080 macroblocks, 1,566,720 stock I420 bytes and 2,252,133 CABAC bits through positive termination at MB16079 with range 262 and offset 263. The monitor checked all 19 IDs across 219,562 accepted requests. Nineteen first uses took the registered lookup. Five other cold observations used the retiring same-index state. The mirror forwarded 118,187 requests, including **34,958** on the retiring command edge. [Exact VCL4 replay and source hashes](sony-au0-chroma-level-hot-vcl4.json)

| Measured bridge edge | Chroma map turnover | Chroma level mirror | Saved |
| --- | ---: | ---: | ---: |
| Synchronous chroma level reads | 118,206 | 19 | 118,187 |
| Bridge idle with no worker offer | 1,157,568 | 1,184,547 | −26,979 |

Every other measured bucket matches the control. There were no blocked mirror commands in this native run. The slice remains **1,130,275 clocks** above the 32 Hz budget at 125 MHz. A fitted clock reduction of roughly 1.8% from the control would erase this cut's modeled speed gain.

This isolated cut adds level context select and another OR input at the shared hot context interface. The decode recurrence and level handoff stay unchanged. Any modeled cycle gain still needs fitted throughput and resource confirmation at 125 MHz.

## Reproduction

Supply the same native input, exact independent stock raster, and previously sealed source stages to the one-worker model. The original VCL4 replay retains the three-cycle source and syntax gap schedule.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_chroma_level_hot.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CHROMA_LEVEL_HOT_VCL4" \
  --verilator "$VERILATOR" --sources "$CHROMA_TURNOVER_VCL4" "$CHROMA_HOT_VCL4" \
  "$LUMA8_HOT_VCL4" "$LEVEL_HOT_VCL4" "$SIGN_FIRST_VCL4" "$AU0_LUMA8_MAP_VCL4" \
  "$AU0_HOT_CONTEXT_VCL4" "$AU0_MAP_TURNOVER" "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
