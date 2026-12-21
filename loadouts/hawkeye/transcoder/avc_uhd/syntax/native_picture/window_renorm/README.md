# Bounded-window CABAC renormalization for Sony AU0

The opt-in leaf reads a nine-bit view of a bounded reservoir. A leading-zero count determines how many bits the range needs. It applies the corresponding shifts to the range, offset and input suffix together, and advances the arithmetic bit position only when the complete suffix is available. Initialization takes exactly nine bits, bypass takes one, and terminate-one leaves subsequent bits to the caller. The existing slice feeder can prefetch one bit per clock into the 16-bit native buffer. It keeps its original drain and error handling. The staged integration checks exhaustion against the arithmetic window's demand and clears prefetched padding at slice completion.

The default mode shifts the registered range after command acceptance. The fused mode can normalize on the acceptance edge when the complete suffix is already buffered. This adds the range-table selection, offset comparison, leading-zero count and variable shifters to one path. Arria 10 timing and area remain unmeasured.

Both modes passed 40,198 commands and 1,176 initializations per schedule using independent CABAC arithmetic vectors. The three schedules cover immediate eight-bit refills, stalled one-bit refills, and stalled variable-width refills. The checks include response backpressure, resets, exact consumed positions, maximum seven-bit LPS, and an incomplete initial offset or renormalization suffix followed by a valid refill. [Arithmetic receipt](sony-au0-window-arithmetic.json)

## Original VCL 4 with stalled syntax and source input

The slowest original AU0 slice spans MB12000–16079. The isolated native replay leaves the sealed residual context bridge in place. Both window modes match every macroblock's arithmetic state, all **1,566,720** stock I420 bytes, **2,252,133** consumed bits and the original positive termination. The three command classes total **3,009,011**. [Native VCL 4 receipt](sony-au0-window-vcl4.json)

| Arithmetic mode | Measured slice cycles | Renormalizations in a separate cycle | Command-plus-renormalization lower bound |
| --- | ---: | ---: | ---: |
| Sealed serialized renormalization | 12,418,765 | 1,705,541 shift clocks | 4,714,552 |
| Staged window | 11,990,313 | 1,267,372 | 4,276,383 |
| Fused window | 10,751,269 | 0 | 3,009,011 |

Each window mode has nine source-wait clocks. The fused mode handled all 1,267,372 renormalizations at command acceptance. The 125 MHz, 32 pictures/s budget is 3,906,250 cycles. The staged lower bound exceeds it by 370,133 cycles even with one command accepted per clock. The fused lower bound leaves 897,239 cycles for the other work, while the measured slice still exceeds budget by 6,845,019 cycles. These bounds omit context and syntax service latency, pixel retirement, and physical timing.

The trace contains 962,579 one-bit renormalizations and 304,793 multi-bit renormalizations. A potential timing cut would fuse only the one-bit case and leave the variable shifts in the separate stage. Its command-plus-renormalization lower bound would be 3,313,804 cycles, leaving 592,446 cycles before context, syntax and pixel work. The receipt measures the staged and all-width fused variants.

```sh
ionice -c3 nice -n 19 python3 test_window_arithmetic.py "$CABAC_WINDOW_CHECK" --verilator "$VERILATOR"
ionice -c3 nice -n 19 python3 replay_window_native.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" "$CABAC_WINDOW_NATIVE" --verilator "$VERILATOR"
```

Use the private outputs of the [native AU0 reproduction](../README.md#reproduce) and [context handoff reproduction](../context_handoff/README.md#reproduce). Both runners use one build worker and require a fresh output directory.
