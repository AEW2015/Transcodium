# I16 DC/AC map successor precompute

The opt-in shared map worker registers the two possible successor context IDs when the current bin request is accepted. On the response edge it can issue the selected context immediately to a ready bridge. A successor that stalls remains the same request at the next clock. False coded-block flags, terminal last flags, inferred final coefficients, and failed replies suppress unnecessary requests.

Both standalone models match the exhaustive preexisting significance and coded-block oracle. The tests cover all 65,536 DC and 32,768 AC masks, all 512 coded-block neighbor cases per block type, every injected reply error position, and reset with a request in flight. The ready schedules accept 2,025,606 successors on the response edge. The stalled schedules accept 1,519,277 on that edge and check 506,329 held successors. [Directed map receipt](sony-au0-i16-map-turnover-directed.json)

```sh
ionice -c3 nice -n 19 python3 test_map_turnover.py "$AU0_MAP_TURNOVER_TEST" --verilator "$VERILATOR"
```

The test uses fresh staged sources and one build worker per model. It leaves the sealed 8,467,741-cycle VCL4 candidate in place.

## Original AU0 VCL4 comparison

With the same coefficient-turnover bridge and fused CABAC core, the staged map cut reconstructs the entire original VCL4 in **7,714,605 modeled cycles**. It saves **753,136** against the sealed coefficient-turnover run. Both runs match all 4,080 macroblocks, all 1,566,720 independent stock I420 bytes, the 2,252,133-bit position and the positive termination at MB16079. [Joined VCL4 receipt](sony-au0-i16-map-turnover-vcl4.json)

DC overlaps 89,533 response/request edges and AC overlaps 660,491. The two map workers still launch 804,050 synchronous context reads and issue zero replacement commands to arithmetic on the response edge. The registered context read remains after the new request admission. The measured slice exceeds the 32 Hz comparison slot by 3,808,355 cycles. Fitted timing and hardware remain unmeasured.

```sh
ionice -c3 nice -n 17 python3 replay_map_turnover.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$AU0_RECENT_CONTEXT_WORK" "$AU0_LEVEL_TURNOVER" "$AU0_MAP_TURNOVER" \
  --verilator "$VERILATOR"
```

## Remaining VCL4 issue cycles

The sealed coefficient-turnover run recorded 5,116,176 residual clocks with the arithmetic unit ready and no bin offered. The residual monitor counts request launches separately from the following synchronous lookup completion. [Measured coefficient-turnover VCL4](../level_turnover/README.md)

| Arithmetic idle edge | Cycles |
| --- | ---: |
| New context lookup launched | 1,809,570 |
| Response retires with no replacement request | 1,776,839 |
| Bridge idle with no worker request | 1,529,586 |
| Cold-context initialization stage | 181 |

The lookup launches include 1,668,232 requests from bridge idle and 141,338 accepted response replacements that could not issue to arithmetic immediately. The monitor does not identify which unreplaced responses came from a map versus a level or block boundary. The hard arithmetic floor is 3,009,011 command clocks. Even removing every lookup, unreplaced response and cold initialization bubble would leave 4,881,151 clocks if the measured no-offer and non-residual work stay fixed. That is 974,901 clocks above the 3,906,250-clock slot.

The hot-context successor mirrors initialized SIG and LAST values in two small banks and forwards the selected value to arithmetic. It measures the benefit of eliminating the remaining synchronous reads from map successors. A separate timing cut could prefetch both branch values on command admission and select after the response. [Measured hot-context successor](../map_hot_context/README.md)
