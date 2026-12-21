# Sony UHD IDR entropy issue schedule

Original Sony AU0 VCL4 takes **6,634,965 modeled cycles** with the LUMA8 turnover cut and three-cycle feeder gaps. It matches 4,080 macroblocks, 1,566,720 stock I420 bytes, and positive termination at MB16079. At 125 MHz, a 32 Hz picture interval allows **3,906,250 cycles**. The measured slice exceeds it by **2,728,715 cycles**. [Sealed RTL replay](../luma8_map_turnover/sony-au0-luma8-map-turnover-vcl4.json)

| Disjoint cycle accounting | Cycles |
| --- | ---: |
| Outside residual bridge phase | 403,037 |
| Residual response retirement | 2,948,528 |
| Worker had no request while bridge idle | 1,542,470 |
| Request after a response without same-edge replacement | 764,611 |
| Synchronous context lookup | 976,136 |
| Separate command launch after a cold lookup | 181 |
| Bridge waiting for response | 2 |

An optimistic projection removes all 1,740,928 context-lookup, replacement and cold-staging cycles while leaving other work fixed. It lands at **4,894,037 cycles**, with **987,787** still to remove. The underlying slice uses 3,009,011 arithmetic commands. At one command per cycle plus initialization, it leaves 897,238 clocks in the interval for every other dependency, interface stall, and retirement tail. A two-cycle recurrence on every command would use at least 6,018,022 clocks before other work. [Issue analysis and source pins](sony-au0-vcl4-issue-schedule.json)

## Arithmetic recurrence

The streaming oracle replay checks the bit position, arithmetic range, offset, transform class and termination at every VCL4 macroblock. Its command counts agree with the RTL. These are trace opportunities for two bins on one edge, with the second bin dependent on the first result.

| Disjoint opportunity | Pairs | One-cycle-per-pair improvement prerequisite |
| --- | ---: | --- |
| SIG followed by LAST | 454,510 | Prepare LAST before SIG and select it when SIG is one. |
| All adjacent decisions in the same coefficient map, including SIG/LAST | 588,517 | Prepare both legal successors and their state values. |
| Any two adjacent bypasses | 48,118 | Determine that two bypass bins may safely retire together, including unary escape prefixes. |
| Known fixed escape suffix and sign | 20,799 | The prefix has already established the remaining width and the reservoir has both bits. |

The first row is included in the second, and the fourth is included in the third. Pairing every eligible same-map decision and every adjacent bypass once would save at most 636,635 edges on this trace. Under the fixed-work projection it would still miss by **351,152 cycles**. Restricting bypass pairing to the known suffix and sign raises that gap to **378,471 cycles**. The 546,583 bypasses include 450,347 runs of length one. The executable proof checks all **390,660** normalized range, offset and two-bit combinations for two-bypass arithmetic equivalence. Hardware would still need exact reservoir credits and EOS handling.

Precomputing both successor context values alone hides a lookup. A two-decision cell must also preserve the serial effects on range, offset, remaining input bits and context writeback. Test branch and range candidates before the current response selection, with a single-bin path for missing lookahead, stalls, cold contexts and terminal flags. Report cycles and fitted clock together. A serial duplicate arithmetic cascade that lengthens the clock enough can reduce real throughput even when the cycle count improves.

The first two-decision candidate restricts the first bin to its most probable symbol (MPS) with zero renormalization. In that case the first bin leaves the offset and bit position intact. Read the second context early and prepare its four LPS widths in parallel. The first updated range selects one width, and the second comparison uses the original range minus the sum of the two LPS widths. Exact trace replay checked this arithmetic on **539,528 adjacent map decisions**. There are **382,245 disjoint candidate pairs**, including **873** that need same-context probability forwarding and **229,723** across I16 DC and AC. The proof checks the second decision, adapted state, shifted range, offset before shifted-in bits and consumed bit count. The issue rate of a fitted lane still depends on context and bit-reservoir credits and the new range-select path. [Sony trace receipt](sony-au0-vcl4-mps-pairs.json) · [H.264 look-ahead parsing](https://cecs.uci.edu/~papers/icme06/pdfs/0000357.pdf#page=3) · [Two-candidate pipeline and context forwarding](https://eems.mit.edu/wp-content/uploads/2014/10/sze_jssc_2012.pdf#page=3)

The isolated RTL arithmetic passed **178,212 directed vectors** and all **539,528 eligible source pairs**. The next integration can start with the **112,584 nonoverlapping I16 SIG-to-LAST pairs**. Their contexts fall in separate SIG and LAST banks. Give each bank its own writeback so both context updates retire on the same edge. The map worker can retire both bits together when it has storage credit and the reservoir has the second bin's required bits. Preserve the current single-bin path when the pair cannot retire, and measure stalls, initiation interval and fitted slack before expanding the set of pairs. [RTL arithmetic and fallback test](mps_pair/sony-au0-vcl4-rtl-pair.json)

## Next source cut

Extend the sealed level worker's response/request handoff across **SIGN into the next coefficient**. The existing turnover stops at SIGN and publishes a coefficient before another input starts. Before issuing SIGN, the block owner can extract the next set position from its remaining coefficient mask and compute the next FIRST and continuation context indices using the known unsigned magnitude and next equality/greater-than-one counts. Preserve an output holding slot for the retiring coefficient. On the SIGN response edge, publish that signed level and admit the precomputed next request only when its validity, context and output credit are satisfied. A stalled successor keeps its prepared descriptor. An error, coefficient overflow, reset, or last coefficient suppresses the successor. This leaves the existing sign-dependent signed-16 legality check in the commit path. [Sealed level worker turnover](../level_turnover/README.md)

Start with the I16 block owner. The exact trace shows 228,706 I16 sign-to-next-level decision edges, 89,279 LUMA8, and 54,244 chroma. These are opportunities to reclaim current transition work. The RTL monitor must assign each saved edge to an existing category before combining it with any projected lookup or replacement saving. Add worker phase and coefficient/header backpressure to the current issue monitor to identify the remaining no-offer buckets. Compare full VCL4 pixels, termination and issue counters before extending this cut to other level families.

## Slice ownership and downstream service

All eight original VCL slices issue **23,796,413** arithmetic commands. At one bin per clock and 125 MHz, seven arithmetic lanes are the theoretical aggregate minimum. The two shortest slices alone require 5,791,053 clocks if run consecutively on a single lane. The checked seven-lane arithmetic-only schedule finishes in **3,399,488 cycles** by suspending and resuming six slices. It never issues two simultaneous commands for one slice. It assumes instant state handoff, live input on every scheduled edge, and no additional work. A lane switch must preserve the slice-owned range, offset, bit reservoir and remaining syntax, plus current context and pending updates. [Whole-picture command counts](../context_handoff/sony-au0-context-handoff.json)

Start integrated testing with eight local entropy owners, one per original slice, and measure actual transform demand before choosing how many transform lanes to instantiate. With the header and completed residual block staged in bounded FIFOs, entropy can advance across block completion while reconstruction consumes earlier blocks. Retain each slice's ordering and give reconstruction local left and top pixel edges. The corresponding entropy neighbors are syntax metadata. Keep the per-band DDR writer and all-eight publication barrier, and gate success on positive entropy termination, full band coverage, and all accepted B responses. Measure queue occupancy and writer retirement against sustained picture deadlines under backpressure. The existing eight-band writer replay retires 388,800 32-byte writes in 1,323,648 modeled clocks under its stressed schedule with captured samples. Its independent service result can size the next joined test. The full source produces **398,131,200 I420 payload bytes per second** at 32 Hz before scaler reads or output traffic. [Exact eight-band writer replay](../../../surface/au0_picture_fence/sony-au0-picture-surface-fence.json)

This work measures source command counts and existing simulation cycles. The pair capacity and parallel issue schedule are projections. Joint eight-slice reconstruction, DDR contention, 125 MHz timing and physical throughput remain to be measured.

## Reproduce the trace and issue budget

Use the vector file and source tree from the exact [native AU0 replay](../README.md) and the `residual-issue-monitor.log` generated by [LUMA8 turnover](../luma8_map_turnover/README.md). The profile uses one Python process and writes a compact receipt.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 profile_vcl4_issue.py \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$PRIVATE_FFMPEG_REFERENCE/src" \
  "$AU0_LUMA8_MAP_VCL4/residual-issue-monitor.log" > /tmp/sony-au0-vcl4-issue-schedule.json
cmp /tmp/sony-au0-vcl4-issue-schedule.json sony-au0-vcl4-issue-schedule.json
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 profile_vcl4_mps_pairs.py \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$PRIVATE_FFMPEG_REFERENCE/src" \
  > /tmp/sony-au0-vcl4-mps-pairs.json
cmp /tmp/sony-au0-vcl4-mps-pairs.json sony-au0-vcl4-mps-pairs.json
```
