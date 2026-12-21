# LUMA8 significance and last-map successor precompute

The opt-in progressive LUMA8 map registers two 9-bit choices at current request acceptance. One is the last-flag context for the current scan position. The other is the significant-flag context for the next position, with a bit qualifying whether that request exists. The returned bin selects an already registered context. An unaccepted successor remains the same registered request on the next clock. An asserted last flag, a terminal inferred coefficient, or a failed response suppresses the successor.

The standalone scoreboard uses independently pinned FFmpeg context and inverse-scan tables. Both schedules check **241** synthetic macroblocks, **586** blocks and **32,142** bins, including individual significance at every scan position, dense and sparse groups, and **126** injected map-reply faults. The ready schedule accepts **25,106** map successors with the retiring response. The stalled schedule accepts **16,677** that way and checks **8,429** held successors. The compiled level worker is the same one used by the sealed hot-context VCL4 candidate. [Directed receipt](sony-au0-luma8-map-turnover-directed.json)

The cut removes the LUMA8 context table read from the response-to-request portion of a successful turnover. The table reads prepare the next registered choices on the accepted request edge. This adds two 9-bit context registers and one validity bit at RTL. The existing hot-context-to-CABAC path still includes response selection, context muxing, range calculation and fused renormalization. Fitted timing and resource usage remain unmeasured.

```sh
ionice -c3 nice -n 19 python3 test_luma8_map_turnover.py "$PRIVATE_FFMPEG_REFERENCE/src" \
  "$AU0_LEVEL_TURNOVER/avc_cabac_i16_dc_level.sv" "$AU0_LUMA8_MAP_TEST" --verilator "$VERILATOR"
```

## Original AU0 VCL4

The joined candidate reproduces **4,080 macroblocks**, **1,566,720 stock I420 bytes**, and **2,252,133 consumed CABAC bits** through the exact positive termination at MB16079. Under the original three-cycle-gap schedule it takes **6,634,965 modeled clocks**, saving **345,624** over the sealed 6,980,589-clock control. The real LUMA8 SIG and LAST paths accept 169,340 and 92,864 same-edge successors respectively. At an assumed 125 MHz the slice would take **53.080 ms** and it remains **2,728,715 cycles** over the 32 Hz slot. [Joined receipt and complete class histogram](sony-au0-luma8-map-turnover-vcl4.json)

| Remaining synchronous context reads | Read count |
| --- | ---: |
| I16 map | 54,084 |
| LUMA8 map | 166,109 |
| Chroma map | 242,006 |
| I16 coefficient levels | 320,926 |
| LUMA8 coefficient levels | 74,805 |
| Chroma coefficient levels | 118,206 |

The residual worker still has 1,542,470 no-offer clocks and 764,611 responses without replacement, including 463,018 bypass responses. Erasing every remaining lookup, response gap and cold staging clock would leave 4,894,037 cycles if the measured no-offer clocks and work outside residual handling stay fixed. A 125 MHz design still needs to shorten coefficient and block transitions. A physical timing audit must cover the response selection through context muxing and CABAC launch at the 8 ns target. Registering both branch state values before selection would provide a separate cutoff to test against that path.

```sh
ionice -c3 nice -n 17 python3 replay_luma8_map_turnover.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$AU0_RECENT_CONTEXT_WORK" "$AU0_LEVEL_TURNOVER" "$AU0_MAP_TURNOVER" \
  "$AU0_HOT_CONTEXT_VCL4" "$AU0_LUMA8_MAP_VCL4" --verilator "$VERILATOR"
```

The joined runner pins the [previous I16 hot-context slice](../map_hot_context/README.md), stages the exact standalone LUMA8 variant, and adds only the lookup classification monitor.
