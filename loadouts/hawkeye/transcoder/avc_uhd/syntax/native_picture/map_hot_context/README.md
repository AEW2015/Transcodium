# Mirrored hot contexts for the Sony I16 coefficient maps

The opt-in bridge reads initialized SIG and LAST context state from two local 29-entry banks. They mirror committed writes to the authoritative context bank, including the MPS bit, and clear their validity at a slice boundary. The retiring response's writeback has priority over a same-index mirrored value. Cold entries and indices outside the two banks keep the existing synchronous lookup. A direct command that stalls retains the selected context in the bridge's existing command register.

The directed test covers all 58 entries, four range fenceposts, cold fallback, simultaneous retirement and warm issue, same-index writeback priority, command and response stalls, failed-response suppression, and reset invalidation. [Directed receipt](sony-au0-map-hot-context-directed.json)

## Original AU0 VCL4

The three-cycle-gap VCL4 run matches all **4,080 macroblocks**, **1,566,720 stock I420 bytes**, **2,252,133 consumed CABAC bits**, and the positive termination at MB16079 with range 262 and offset 263. Runtime is **6,980,589 modeled cycles**, down **734,016** from the sealed map-turnover run. The new histogram compares every hot value against the authoritative bank. [Exact VCL4 result and per-index histogram](sony-au0-i16-map-hot-context-vcl4.json)

| Bank | Inclusive context indices | Requests | Same-edge hot issues | Cold lookups |
| --- | --- | ---: | ---: | ---: |
| SIG | 105–133 | 470,153 | 470,124 | 29 |
| LAST | 166–194 | 279,871 | 279,842 | 29 |

All 58 cold lookups are first uses of distinct indices. The two banks eliminate 749,966 registered reads, reducing the total residual lookup count from 1,809,570 to 1,059,604. Coded-block flag indices continue through the existing path. The full slice still exceeds the 3,906,250-cycle slot by **3,074,339 cycles**. This variant reads only the selected context. The added combinational path from the selected successor through the bank and arithmetic issue still requires fitted timing analysis.

| Residual arithmetic idle edge | Cycles |
| --- | ---: |
| Bridge idle with no worker offer | 1,542,422 |
| Context lookup launched | 1,059,604 |
| Response retired without a replacement | 1,026,815 |
| Cold-context command staging | 181 |

The I16 map accounts for 54,084 of the remaining lookups, including the 58 cold entries. The other 1,005,520 lookups belong to the remaining map and coefficient-level paths. The current counters do not split those requests by worker. A fixed-rest estimate that eliminates all lookup and replacement bubbles still leaves 4,893,987 cycles, or 987,737 above the slot, if measured no-offer and non-residual work stay fixed. The [standalone LUMA8 successor cut](../luma8_map_turnover/README.md) stages the next map request while retaining the existing arithmetic.

```sh
ionice -c3 nice -n 19 python3 test_hot_context.py \
  "$AU0_LEVEL_TURNOVER/avc_cabac_residual_context.sv" "$AU0_HOT_CONTEXT_TEST" --verilator "$VERILATOR"

ionice -c3 nice -n 17 python3 replay_hot_context.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$AU0_RECENT_CONTEXT_WORK" "$AU0_LEVEL_TURNOVER" "$AU0_MAP_TURNOVER" \
  "$AU0_HOT_CONTEXT_VCL4" --verilator "$VERILATOR"
```

The joined run pins the [coefficient-turnover](../level_turnover/README.md) and [map-turnover](../map_turnover/README.md) controls. Both commands compile one worker at a time into fresh private output directories.
