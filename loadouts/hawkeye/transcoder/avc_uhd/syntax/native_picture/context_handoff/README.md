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
