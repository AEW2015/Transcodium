# Same-edge residual level requests on original Sony AU0 VCL4

The opt-in coefficient-level worker derives the next bin request while retiring the current bin response. When the bridge cannot accept it, the worker holds the same request in its existing registered request state. If the next decision uses the context being committed on that edge, the bridge uses the retiring response's state and MPS. A response error suppresses lookahead. The existing map walkers and fused CABAC arithmetic remain in the replay.

Original VCL4 with three-cycle input and syntax gaps reconstructs the same **4,080 macroblocks** and **1,566,720 stock I420 bytes** in **8,467,741 modeled cycles**, saving **1,195,564** against the sealed recent-context replay. It matches all 2,948,528 residual requests and responses, all 2,252,133 consumed CABAC bits, and the positive stop at MB16079, range 262 and offset 263. [Measured VCL4 receipt](sony-au0-level-turnover-vcl4.json)

The monitor counted 1,171,689 request/response overlaps, including 1,030,351 same-edge arithmetic issues and 444,210 forwarded current context updates. The existing coefficient test passes 65,536 signed cases, 44 injected response faults, four overflow cases and two invalid count cases per fallback schedule.

The measured slice still exceeds the 3,906,250-cycle comparison slot by **4,561,491 cycles**. The new direct path from the retiring bin through next-kind selection and context forwarding to arithmetic issue needs fitted timing assessment.

```sh
ionice -c3 nice -n 19 python3 replay_level_turnover.py "$PRIVATE_FFMPEG_REFERENCE" \
  "$NATIVE_AU0_WORK" "$AU0_RECENT_CONTEXT_WORK" "$AU0_LEVEL_TURNOVER" --verilator "$VERILATOR"
```

The runner checks the original stock oracle, native vectors and [recent-context work directory](../context_handoff/README.md). It stages only the worker and bridge changes plus a turnover monitor in a fresh output directory.
