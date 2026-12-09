# P1 e049 Bank A private reset release

The exact `e0494d26…` Arria 10 routed report shows **−1.018 ns** setup slack on the 5 ns Bank A user clock at the slow 900 mV, 100 °C corner, with **−80.418 ns** Bank A setup TNS. The generated `reset_sync_pri_sdc_anchor` drives `a_memory_ready~0`, then HMC `command_ready`, native queue `pop`, and `a_native_commands|read_bank|ena`. The fitted and model wrapper, native buffer, batch command module and read window match byte for byte. [Source and path receipt](p1-q116-bank-a-native-release-directed.json)

The candidate carries over the proven P4 Bank A release register. Raw PHY reset asserts it asynchronously. The first Bank A user-clock edge releases only the private calibrated command path. The same register qualifies the batch's native admission, the command queue reset and the registered HMC launch. The public `a_memory_ready` and AR capture continue to open on raw reset release and live calibration. The raw batch reset, address buffer, read window and return buffers preserve the original behavior. Live `a_cal_success` and `a_cal_failed` continue to suspend launches immediately during calibration loss. [P4 reference and directed proof](../../../../tests/prores-lt-functional/p4-address/c8-bank-a-native-release.md)

The exact extracted command comparison accepts **2,565** mixed commands and retires **2,562** in order, with three pending discarded by PHY reset. It covers **475** calibration fault cycles with outstanding debt and **96 consecutive** warm commands. The only initial command skew is one private release edge. The public ready result is cycle-identical.

The exact Bank A AR buffer, batch, 16-entry read window, native queue, launch and return stages accept **six 256-byte requests**. Four requests drain under read-response and HMC backpressure. A fifth loses eight funded native beats on raw reset, and a fresh sixth drains without stale data. Both control and candidate return **40 exact 32-byte beats** in **20 ordered 64-byte segments**, with **20 held return cycles**, matching public AR readiness, HMC issue and AXI return timing. The test checks addresses, payload data, request IDs, RLAST and completion after the outstanding stages drain. It exercises the Bank A read path with modeled native returns.

The original route also has calibration-origin paths to `a_native_commands|read_bank`. The named readback setup paths are `a_bridge|verify_head[0]` to `a_bridge|verify_expected[17]` at **−0.203 ns**, and `a_bridge|verify_expected[137]` to `a_bridge|mismatch_groups[2]` at **−0.112 ns**. This reset overlay leaves both readback endpoint families byte-identical. Remeasure Bank A setup, hold, recovery and removal on any fitted successor. Candidate routed timing and physical throughput remain unmeasured.

## Reproduction

Point `E049_RUN` at the exact integration directory containing `paired` and `signoff`. Run the extracted proof in a fresh output directory. `preview` emits only the 17 KiB candidate wrapper. The separate `checked_candidate` function verifies the original EMIF input and resulting source against the directed receipt for later composition.

```sh
PYTHONDONTWRITEBYTECODE=1 ionice -c3 nice -n 17 python3 stage_q116_bank_a_native_release.py \
  compare "$E049_RUN" "$BANK_A_DIRECTED" --verilator "$VERILATOR"
PYTHONDONTWRITEBYTECODE=1 python3 stage_q116_bank_a_native_release.py preview \
  "$E049_RUN" "$BANK_A_CANDIDATE_SV"
```
