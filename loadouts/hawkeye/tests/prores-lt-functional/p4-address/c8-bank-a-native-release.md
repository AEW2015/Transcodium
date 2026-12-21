# P4 Bank A native command reset release

The `4dd19d0…` final routed report has three Bank A user-clock setup failures at 5.000 ns and the slow 900 mV, 100 °C corner. The hard PHY `reset_sync_pri_sdc_anchor` reaches `a_native_commands|occupied[0]` and its duplicate through qualification, HMC `command_ready` and the registered-queue pop enable. Both report **−0.128 ns**. The third path reaches `a_hmc_launch|hmc_payload[163]` at **−0.088 ns**, giving **−0.344 ns** Bank A total negative setup slack. The routed STA report SHA-256 is `6ce3f2ca37aaf0169bb7b4fd688632a73a3a6a7c7a75a53179f87e1ab81e7299`.

The successor adds one preserved Bank A user-clock reset release register. It has asynchronous assertion from the original PHY reset and releases on the first Bank A user-clock edge. The bridge, native command queue and HMC launch use the local release for native calibration qualification and command ownership. The public `a_memory_ready` expression and its address admission path retain the original PHY reset and calibration checks. Live `cal_success` and `cal_failed` still gate new native handshakes and HMC strobes immediately. A stalled command resumes in order after calibration recovers.

The directed test extracts the exact 321-bit queue and HMC launch bindings from both variants. They each accepted **2,565** commands, retired **2,562** in order, and flushed **three** pending commands on raw PHY reset. The test held an outstanding command across **475** calibration-fault cycles and verified **96 consecutive** warm commands with cycle-identical source ready, strobes and payloads. A command offered on PHY release waited **one private Bank A edge** while the public calibrated-ready indication retained its original cycle. [Directed receipt](c8-bank-a-native-release-directed.json)

The next routed review can check the generated reset anchor to the local release register, local release to native queue and HMC launch, and the unchanged public reset and calibration destinations across setup and hold. The standalone paired identity is `0509c63c20ee6dfb0dc5aa701f28fc57f1bdab59f48e273c1878af23101b26ea`. Routed timing and physical DDR testing remain open.

From this directory, set `P4_CONTROL` to the exact `4dd19d0…` paired root with `fit-project` and `model-project`. Give both commands fresh output directories.

```sh
ionice -c3 nice -n 17 python3 stage_c8_bank_a_native_release.py compare \
  "$P4_CONTROL/model-project" "$PROOF_OUTPUT" --verilator "$VERILATOR"
python3 stage_c8_bank_a_native_release.py stage "$P4_CONTROL" "$PAIRED_OUTPUT"
```
