# I16 coefficient SIGN-to-FIRST turnover

The opt-in overlay carries consecutive I16 DC and AC coefficients within one marked block through the existing level decoder. The block owner supplies a registered remaining-level count. When the leaf issues SIGN, it registers the next FIRST and continuation context choices for unsigned magnitudes of one and greater than one. Returning SIGN selects the already prepared branch, commits the current signed level, and offers the next FIRST on the same edge. A held SIGN response supplies the pending coefficient if the output stalls. If the next request stalls after the old coefficient retires, the leaf stores that request with its selected context. A fault, invalid signed 16-bit level, reset, or last coefficient prevents a successor.

The sealed control retires SIGN, publishes its result, starts the next level, then issues FIRST. The ready overlay test reduces the measured SIGN-to-FIRST interval from three clocks to zero for every one of **2,766** handoffs. Its two I16 flavors match **55,536** syntax commands and **3,150** signed coefficients in each of the ready and stalled schedules. The stalled schedule covers **1,535** direct handoffs, **1,231** delayed handoffs, and stable request and result payloads. Across both flavors, **82** injected or range/count faults and **four** resets at held SIGN or held FIRST retire without stale output. Both generated block owners pass strict lint. [Directed receipt](sony-au0-i16-sign-first-directed.json)

The native replay retains the existing three-cycle feeder/syntax gaps and complete stock-pixel oracle. Source pinning covers the existing LUMA8 model, the three overlay files and the embedded bridge monitor. Per-macroblock checks assert the original transform class, positive termination, consumed bits, range and offset. The additional monitor counts DC and AC successor offers, accepted bridge requests and same-edge launches into CABAC. The bridge issue monitor accounts separately for worker no-offer edges, requests without same-edge replacement and context lookups. [LUMA8 baseline](../luma8_map_turnover/README.md) · [Independent source command trace](../issue_schedule/README.md)

Original VCL4 completes in **5,912,641 modeled clocks**, saving **722,324** from the 6,634,965-clock control. All 4,080 macroblocks, 1,566,720 stock I420 bytes and 2,252,133 consumed CABAC bits match through positive termination at MB16079 with range 262 and offset 263. The bridge accepted **41,350 DC** and **187,356 AC** successors on the respective SIGN response edges. Of these, **46,104** also launched an arithmetic command on that edge. Other accepted successors used the existing registered lookup path. [Exact VCL4 replay and source hashes](sony-au0-i16-sign-first-vcl4.json)

| Measured bridge edge | LUMA8 control | SIGN-to-FIRST | Saved |
| --- | ---: | ---: | ---: |
| Bridge idle with no worker offer | 1,542,470 | 1,048,852 | 493,618 |
| Request after a response without replacement | 764,611 | 535,905 | 228,706 |
| Synchronous context reads | 976,136 | 976,136 | 0 |

The remaining difference to 32 Hz at an assumed 125 MHz is **2,006,391 clocks**. If every remaining lookup, replacement and cold staging edge disappeared with all other work fixed, the slice would still take 4,400,419 clocks. The updated projection is **494,169** clocks above the slot. Remaining worker no-offer cycles and synchronous context reads are separate targets.

The candidate registers context choices at SIGN issue. At SIGN retirement, the timing path still includes the credit and error checks, context selection, bridge lookup or forwarding and CABAC command admission. Signed coefficient forwarding must also meet the block owner's write deadline. Whole-design Arria 10 timing and physical throughput remain open.

## Reproduction

Generate the three-file overlay or run one directed build against the sealed within-coefficient turnover control. Give each command a fresh output directory.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 stage_sign_first.py "$SIGN_FIRST_OVERLAY"
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 test_sign_first.py \
  "$SIGN_FIRST_DIRECTED" --verilator "$VERILATOR"
cmp "$SIGN_FIRST_DIRECTED/sony-au0-i16-sign-first-directed.json" sony-au0-i16-sign-first-directed.json
```

Use the same native vectors, independent stock oracle and compiled source work directories required by the [LUMA8 replay](../luma8_map_turnover/README.md). The runner finds the sealed source bytes by filename and hash in the supplied directories or the repository. It applies the isolated I16 replacement in a fresh one-worker directory.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 replay_sign_first.py \
  "$PRIVATE_FFMPEG_REFERENCE" "$NATIVE_AU0_WORK" "$SIGN_FIRST_VCL4" \
  --verilator "$VERILATOR" --sources "$AU0_LUMA8_MAP_VCL4" "$AU0_HOT_CONTEXT_VCL4" \
  "$AU0_MAP_TURNOVER" "$AU0_LEVEL_TURNOVER" "$AU0_RECENT_CONTEXT_WORK"
```
