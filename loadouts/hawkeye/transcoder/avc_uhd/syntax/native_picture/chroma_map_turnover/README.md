# Chroma map request turnover

The opt-in worker registers the LAST address at the current position and the SIG address at the next position when it accepts a map request. A coded-block flag prepares the initial SIG address instead. The retiring symbol selects one registered address. If the bridge cannot accept the offered successor, the worker retains its exact address in the request state. A missing response keeps the request idle. A failed response, a completed map or reset suppresses the successor. The original inferred terminal coefficient, chroma level decoder and block result are preserved.

The paired native model also runs a separate directed worker. It checks a blocked first request, a blocked CBF-to-SIG successor, an absent response, two back-to-back replacements, reset with an outstanding map request, and a failed CBF response whose error result stalls at the sink. Native instrumentation counts CBF, SIG and LAST sources separately and compares the two latter counts with the independent original arithmetic trace. [Source trace](../issue_schedule/sony-au0-vcl4-issue-schedule.json) · [Chroma context bank control](../chroma_map_hot/README.md)

VCL4 completes in **5,127,733 cycles**, down **156,348** from the chroma mirror control. The replay matches all 4,080 macroblocks, 1,566,720 stock I420 bytes, and 2,252,133 CABAC bits through positive termination at MB16079 with range 262 and offset 263. The bridge accepted **33,291 CBF**, **120,726 SIG**, and **49,333 LAST** replacements on the retiring edge. Of these, **203,316** also launched the next arithmetic command that edge. The other 34 used their cold lookup. The independent trace predicts the same **170,059** SIG and LAST successors. [Exact native and directed result](sony-au0-chroma-map-turnover-vcl4.json)

The cut removes **203,350** edges with a request after a response that had no replacement. The measured worker no-offer count rises by **47,002**. Registered lookup cycles and every other disjoint accounting bucket match the control. The slice remains **1,221,483 cycles** above the 32 Hz budget at an assumed 125 MHz. The next characterization needs per-worker no-offer attribution to distinguish local coefficient or block setup from downstream reconstruction backpressure.

This cut issues one bin at a time. It removes the address addition from the response-to-request path. The remaining same-edge path includes the retiring symbol, valid and terminal checks, request selection, mirror lookup and CABAC launch. Fitted timing must check that path at 125 MHz.

## Reproduction

The runner uses the exact chroma mirror source inventory and the original native vectors with the same three-cycle feeder and syntax gaps. Give it a fresh output directory and the paths to the prior staged sources. The connected directed worker and original VCL4 run in one bounded Verilator build.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_chroma_map_turnover.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$CHROMA_TURNOVER_VCL4" \
  --verilator "$VERILATOR" --sources "$CHROMA_HOT_VCL4" "$LUMA8_HOT_VCL4" \
  "$LEVEL_HOT_VCL4" "$SIGN_FIRST_VCL4" "$AU0_LUMA8_MAP_VCL4" "$AU0_HOT_CONTEXT_VCL4" \
  "$AU0_MAP_TURNOVER" "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
