# P4 Bank A PIO grant

The routed `41926985` image had **−0.242 ns setup** and **−2.000 ns total negative setup slack** on the 5.000 ns Bank A user clock at the slow 900 mV, 100 °C corner. The worst path ran from `ddr|a_bridge|return_valid` to `a_host_arbiter|state.READ`. The same valid signal reached `state.WRITE`, `state.REPLY`, `response_error` and several address flops. The final STA report has SHA-256 `1141e8cfdc26763d39fe2a0138429c6f56f4461ec5f7246f194db44fbe39cd2f`.

The Bank A PIO port still accepts the offer on live bridge idle with no current persona request. It captures the CDC offer before or on that edge and owns the port immediately after grant. A registered `LAUNCH` state consumes the captured tuple and dispatches one bank clock later. The wide payload flops depend on the local PIO offer, and the command state and error outputs depend on the registered launch. Bank B uses the default port behavior. Persona traffic still passes through in `IDLE`, and the native DMA arbitrator, its return buffers and its same-edge credit turnover are outside this source change.

The directed replay compared the original and staged RTL at the PIO port. Each completed **18 PIO operations**, **54 same-edge persona R retirement and AR refill cases**, and **two reset cases**. It checked split AW/W in each order, stalled DDR command and response channels, a held PIO reply, malformed replies, an unaligned PIO address, and a persona request arriving immediately after a PIO grant. The PIO launch added **one bank cycle**. The next routed audit needs to check `return_valid` to the registered launch and existing CDC request-ready consumer as well as the new path from launch to the PIO command state. [Directed receipt](c8-bank-a-pio-grant-directed.json)

From the directory containing the stager, `P4_CONTROL` points to the exact `41926985` parent containing both `fit-project` and `model-project`. Use fresh output directories for each command.

```sh
python3 stage_c8_bank_a_pio_grant.py compare "$P4_CONTROL/fit-project" "$PROOF_OUTPUT" --verilator "$VERILATOR"
python3 stage_c8_bank_a_pio_grant.py stage "$P4_CONTROL" "$PAIRED_OUTPUT"
```

The paired source identity is `a7dfac4f088be0f12d0fb2e88c5b0130ec2e15d206b9235632a699131dd5af2b`. The paired deck has passed source verification. Routed timing and physical replay are pending.
