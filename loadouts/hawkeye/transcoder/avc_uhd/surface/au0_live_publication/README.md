# Live Sony AU0 VCL1 to a fenced I420 write

One RTL replay accepts the unchanged AU0 Annex B preamble and first VCL. It parses both PPSs, uses the actual slice's PPS bank, reconstructs native blocks, and sends them through the chunk adapter to the existing I420 writer. The writer starts on the accepted slice header. The decoder's real terminal status and the drained writer report jointly gate the slice publication.

Both schedules match all **3,840 macroblocks** and **1,474,560** independent stock I420 bytes. Native CABAC reaches the original positive termination at MB3839, bit 2,114,005, range 254 and offset 255. The DDR scoreboard compares all **46,080** aligned writes to stock bytes and drains each response before the single successful publication. [Live decoder and writer receipt](sony-au0-vcl1-live-surface.json)

| Schedule | Last reconstructed pixel | Accepted decoder terminal | Registered writer fence and publication | Peak pending responses |
| --- | ---: | ---: | ---: | ---: |
| Ready | 11,458,261 | 11,458,262 | 11,461,221 | 1 |
| Three-cycle decoder gaps with separate AW, W and B service stalls | 11,690,701 | 11,690,704 | 11,698,132 | 8 |

Ending the original NAL after 44,000 RBSP bytes preserves three already written row bands. The test compares all 8,640 writes to the same stock surface and verifies every B response retires. The decoder reports truncation at cycle 1,962,303, followed by a single failed publication report at 1,962,305. The run produces no successful slice or captured strip.

The result covers one live original slice with modeled DDR. The full AU0 picture fence, subsequent access units, reference lifetime management, and physical DDR stage remain open.

```sh
ionice -c3 nice -n 19 python3 replay_au0_live_surface.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" "$AU0_VCL1_LIVE_SURFACE" \
  --verilator "$VERILATOR"
```

Use the private outputs of the [native AU0 reproduction](../../syntax/native_picture/README.md#reproduce) and [context handoff reproduction](../../syntax/native_picture/context_handoff/README.md#reproduce). The runner pins the prior [live PPS decoder](../../syntax/native_picture/live_pps/README.md) and [captured-block surface replay](../au0_publication/README.md).
