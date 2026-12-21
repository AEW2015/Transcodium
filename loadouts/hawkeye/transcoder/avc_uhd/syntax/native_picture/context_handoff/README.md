# Cached residual CABAC context handoff on native Sony AU0

The residual bridge forwards a warm context from the registered context-bank read to the arithmetic command in the cycle the ROM validates the context index. If the command is stalled, the bridge stores the offered state and MPS and holds them until acceptance. Cold contexts still pass through the command register after QP initialization. The command order, context updates, and prior fast-bypass arithmetic stay in place.

The native replay starts from the sealed bypass build, checks every retained source hash, and stages changes only to the residual bridge and its entropy-controller connections. It compares all eight original Sony AU0 slice outputs directly with the sealed stock I420 hash, checks CABAC state at each native macroblock, and compares all per-slice arithmetic command counts against the bypass control. The directed bridge test exercises delayed context validity, warm command and response backpressure, cold context initialization, invalid response metadata, a failed arithmetic response, and reset during a held command. [Sealed bypass control](../profile/sony-au0-cycle-profile-bypass.json)

| Schedule | Bypass cycles | Context handoff cycles | Cycles saved | Longest candidate slice |
| --- | ---: | ---: | ---: | ---: |
| Zero gaps | 115,609,721 | 96,586,603 | 19,023,118 | 12,223,050 |
| Three-cycle gaps | 116,990,644 | 98,045,148 | 18,945,496 | 12,418,765 |

Each native schedule checks all 12,441,600 I420 samples, 32,400 native macroblock checkpoints, and eight positive CABAC terminations. Per schedule, 19,080,272 warm context reads issue directly and 1,441 cold contexts stay registered. The directed test holds a warm command while its input changes and verifies the latched payload and subsequent context update. [Native context handoff receipt](sony-au0-context-handoff.json) · [Directed bridge receipt](sony-au0-context-handoff-ports.json)

The change creates a timing path from the registered warm context state and ROM-valid control through the command selection and into the CABAC arithmetic registers. Cold QP initialization stays outside that path. At a modeled 125 MHz, the longest stalled slice gives an ideal 10.07 pictures/s bound for eight independent lanes. A 104.91 MHz fit on the new path would match the previous bypass model's longest-slice rate at 125 MHz. Physical clock frequency and utilization remain unmeasured.

## Reproduce

First produce the [original AU0 replay and sealed bypass build](../profile/README.md#reproduce). Keep the bypass build directory for its generated RTL and harness sources. Run each new replay in a fresh private directory.

```sh
python3 replay_context_handoff.py "$CONTEXT_WORK" "$NATIVE_AU0_WORK" "$BYPASS_WORK" \
  --verilator "$VERILATOR"
python3 test_context_handoff.py "$DIRECTED_WORK" --verilator "$VERILATOR"
```

## Residual bypass request forwarding

The longest stalled AU0 slice spends 11,982,536 of 12,418,765 cycles in residual decoding. Its 3,009,011 arithmetic commands and 1,705,541 serial renormalization cycles alone take at least **4,714,552 cycles**, 808,302 above the **3,906,250-cycle** target at 125 MHz. The arithmetic core was ready to await a command for 7,704,179 cycles without accepting one. The residual bridge spends 1,464,546 idle cycles beyond its request-capture edges and 546,583 command cycles issuing bypasses. The source bit stream had zero wait cycles in this run.

The candidate forwards a bypass directly from the accepted residual request to the existing CABAC arithmetic command. If arithmetic cannot accept it immediately, the bridge holds the original command in its registered state. Decisions still use the sealed context lookup and update sequence. A directed comparison checks each returned symbol, context update, consumed bit count, arithmetic range and offset, command stalls, delayed bits, stalled responses, malformed mode, and reset. At most 546,583 cycles can be removed from the original VCL4 schedule by this change alone. [Cycle accounting and directed comparison](sony-au0-residual-bypass-feedback.json)

Original VCL4 passed in **10,213,893 cycles** with both the fused normalization window and the direct bypass bridge. The replay saved 537,376 cycles versus the fused window alone and 2,204,872 versus the sealed context handoff. It matched all 4,080 macroblocks, 1,566,720 stock I420 bytes, and 2,252,133 consumed CABAC bits, with the same positive termination. The fused window completed 1,267,372 normalizations with nine bit waits. The slice remains 6,307,643 cycles over the 32 fps budget. [Fused window baseline](../window_renorm/sony-au0-window-vcl4.json) [Combined original VCL4](sony-au0-window-bypass-vcl4.json)

With one issue per clock, the target leaves **897,239 cycles** for renormalization and all remaining control work. One possible next stage uses a prefetched bit window and computes the full normalization shift at once, consuming exactly the required bits after each accepted command. The residual sequencer can predecode candidate next context addresses, select the correct one after the prior bin, and forward an updated context when that bin commits the same address. Measure the number of renormalizing commands and the shift-length distribution before choosing whether normalization can take a separate cycle or must merge with arithmetic retirement. Hold the bit cursor, arithmetic state, context update, and output until the corresponding handshake retires.

```sh
python3 test_residual_bypass_feedback.py "$DIRECTED_BYPASS_FEEDBACK" --verilator "$VERILATOR"
python3 replay_residual_bypass_window.py "$AU0_ORACLE" "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" \
  ../window_renorm/sony-au0-window-vcl4.json "$COMBINED_VCL4_WORK" --verilator "$VERILATOR"
```

## Direct decisions for the most recent committed context

The opt-in bridge forwards a previously validated context only when the next decision requests the index of the most recent residual context update. It keeps that state across bypass bins and clears it whenever another syntax worker can write the shared context bank. A blocked arithmetic request holds the captured state. Other decisions use the original registered context lookup and cold initialization. The arithmetic miter matched 1,358 responses, found one-cycle savings on 569 unblocked direct decisions, and checked four writes by another owner. [Directed recent-context test](sony-au0-residual-recent-context-directed.json)

Original VCL4 matched stock in **9,663,305 cycles** with the opt-in bridge, 550,588 cycles faster than the previous fused and direct-bypass model. The baseline needed a synchronous lookup for every one of its 2,401,945 residual decisions. The new counters measure 552,817 direct repeat-context issues, 1,849,128 remaining context lookup cycles, and 1,513,903 clocks where the bridge could accept a request and the syntax worker offered none. The worker never presented a request while the bridge was busy. No issued command, context result, or response stalled in the residual phase of the measured slice. [Measured VCL4 attribution](sony-au0-recent-context-vcl4.json)

At cycle `k`, a syntax worker in its response state retires the bin and registers its next request state. At `k+1`, the bridge accepts that request and either issues immediately on a direct hit or starts the synchronous lookup. A direct hit can retire at `k+2`, while a warm lookup hit issues at `k+2` and retires no earlier than `k+3`. A cold lookup also stages its initialized context before issue. The bridge and worker each require disjoint request and response edges. Even with every lookup removed, the 2,948,528 residual bins therefore require at least **5,897,056 cycles**, before reconstruction or other syntax. Reaching 32 fps requires the worker to prepare the next request before the current response retires and the bridge to forward any same-index context update during that turnover.

```sh
python3 test_residual_recent_context.py "$RECENT_CONTEXT_DIRECTED" --verilator "$VERILATOR"
python3 replay_residual_bypass_window.py "$AU0_ORACLE" "$NATIVE_AU0_WORK" "$CONTEXT_WORK" "$BYPASS_WORK" \
  ../window_renorm/sony-au0-window-vcl4.json "$RECENT_CONTEXT_VCL4" \
  --recent-receipt sony-au0-residual-recent-context-directed.json --verilator "$VERILATOR"
```
