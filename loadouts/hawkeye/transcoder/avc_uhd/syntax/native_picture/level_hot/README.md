# Local I16 level context mirror

The opt-in overlay gives I16 DC contexts 227–236 and AC contexts 237–246 their own ten-entry register banks. Together they store **160 logical bits** of context state, MPS and validity before logic. Each mirror commits the authoritative CABAC writes and clears validity on the same local slice reset. Their range is disjoint from the existing SIG/LAST banks. The unchanged bridge gives the retiring same-index writeback priority over the recent value and the local mirror. If arithmetic stalls after request acceptance, the unchanged bridge holds the selected command value in its existing registers. The exact bridge already has a directed retiring writeback, blocked command, and response-stall test. [Sealed bridge handshake test](../map_hot_context/sony-au0-map-hot-context-directed.json)

SIGN-to-FIRST prepares the I16 successor context addresses when SIGN issues. This cut uses those addresses to fetch a warm value at request admission. The additional logic extends request index decode and adds a context selection path into the retiring response-to-next-command handoff. Fitted timing needs to establish whether that edge meets 125 MHz. If it is critical, the next experiment can register the context values during SIGN with a separate prefetch interface and forward any retiring write that supersedes them. Such a register would need to retain the values and index across held SIGN, and invalidate them on reset and error. [SIGN-to-FIRST stage](../sign_first/README.md)

The native replay retains the original three-cycle feeder and syntax gaps. Its monitor checks every I16 level request against the authoritative initialized bit and stored state, including cold misses and the existing same-index update priority. Source pins retain the exact SIGN-to-FIRST deck. The only functional additions are the two small banks and their combination with the SIG/LAST mirror output.

VCL4 completes in **5,619,469 modeled clocks**, down **293,172** from the 5,912,641-clock SIGN-to-FIRST control. All **4,080 macroblocks**, **1,566,720 stock I420 bytes**, and **2,252,133 consumed CABAC bits** match, with positive termination at MB16079 and final range 262 and offset 263. The native monitor observed all **20** indices and checked **598,658** requests. Of 25 cold observations, 20 took the registered lookup and five used the retiring update. [Exact VCL4 replay and source hashes](sony-au0-i16-level-hot-vcl4.json)

| Measured bridge edge | SIGN-to-FIRST | Local level mirror | Saved |
| --- | ---: | ---: | ---: |
| Synchronous I16 level context reads | 320,926 | 20 | 320,906 |
| Bridge idle with no worker offer | 1,048,852 | 1,076,582 | −27,730 |
| Bridge waiting for a response | 2 | 6 | −4 |

The native schedule retired every offered mirror command without an arithmetic acceptance stall. The prior directed test covers command backpressure in the same bridge. The model is **1,713,219 clocks** above the 32 Hz budget at an assumed 125 MHz. **655,230** residual lookup clocks remain, including the 20 I16 cold reads. The shorter clock count still needs a fitted timing audit and physical measurement.

## Reproduction

Use the original stock oracle and native vectors, plus the [SIGN-to-FIRST replays](../sign_first/README.md) named below. The runner stages the overlay and compiles one worker in a fresh directory.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_level_hot.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$LEVEL_HOT_VCL4" \
  --verilator "$VERILATOR" --sources "$SIGN_FIRST_VCL4" "$AU0_LUMA8_MAP_VCL4" \
  "$AU0_HOT_CONTEXT_VCL4" "$AU0_MAP_TURNOVER" "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```

Use `--reuse-linked` with the earlier run directory to rerun with the linked model after verifying its source manifest. The sealed receipt used this option to verify the cold observation count after the original full replay.
