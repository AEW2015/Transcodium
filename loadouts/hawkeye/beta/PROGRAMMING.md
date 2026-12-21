# HawkEye V11d SRAM programming

Choose **one** method for a supervised startup. If V11d is already resident and verified, go straight to the Python API. The notebook never invokes these tools. All methods replace volatile FPGA SRAM and leave flash unchanged.

| Workstation setup | File | Method |
| --- | --- | --- |
| Quartus Programmer | `HawkEye-V11d.sof` | Use the existing approved Program/Configure procedure |
| Linux, USB-Blaster I and openFPGALoader | `HawkEye-V11d-openFPGALoader.zip` | Extract and use the checked launcher below |
| Other compatible SVF player | `HawkEye-V11d.svf` | Use the complete standalone vector with comparisons enabled |

[Release downloads](https://github.com/AEW2015/Transcodium/releases/tag/v0.1.0-beta.2) · [Operator setup and device requirements](https://github.com/AEW2015/Transcodium/blob/hawkeye-h265/loadouts/hawkeye/beta/OPERATOR.md)

## Verify offline

Download the file you need and `HawkEye-V11d-SVF.sha256`. On Linux, run `sha256sum --ignore-missing -c HawkEye-V11d-SVF.sha256` in the download directory. Confirm your selected file appears with **OK**. The original SOF is covered by the original `SHA256SUMS`.

For openFPGALoader, extract the ZIP on the USB workstation. Run these commands in the extracted folder with Python 3.9 or newer. The first two check the kit and SVF without opening any device. The last prints the installed version. The loader is distributed [separately](https://github.com/trabucayre/openFPGALoader/tree/v0.13.1).

```sh
sha256sum -c SHA256SUMS
python3 -IB v11d_svf.py
openFPGALoader -V
```

## Operator only · replace SRAM once

Before accessing JTAG, obtain explicit release, handoff and exclusive control of the board, cable and PCIe host for the full operation. Use your site's bench reservation and preflight procedure. Verify the resident image and recovery target, sufficient time for teardown, matching live and cached PCI identities, topology, BAR allocation, no driver owner and no active DMA. **Stop on stale identity or uncertain state.** Keep the card and workstation connected throughout the operation.

The workstation launcher cannot check the PCIe host or acquire its reservation. Only after the operator completes those checks, connect exactly one USB-Blaster I (`09fb:6001`) to the approved single-device HawkEye chain. Run the following in the extracted folder within the reserved operation.

```sh
python3 -IB v11d_svf.py --program-sram
```

The launcher checks the file digest, requires exactly one TAP at index 0 with ID `02E240DD` and a 10-bit instruction register, checks that the cable did not change and plays the verified bytes once. It checks the exit status and completion message. These are the two openFPGALoader operations it performs, shown for review. Do not repeat them after using the launcher.

```sh
openFPGALoader -c usb-blaster --misc-device 02e240dd,10,HawkEye --detect
openFPGALoader -c usb-blaster --misc-device 02e240dd,10,HawkEye --index-chain 0 HawkEye-V11d.svf
```

For another SVF player, require support for a 189,710,384-bit SDR, multiline vectors, the specified RUNTEST waits, a 24 MHz clock request and masked TDO comparisons. Use the file unmodified on the same verified chain. Stop if the player ignores comparisons. Never use a flash operation or skip a failed comparison.

**After any attempt**, record the exit status, artifact digest and board state. If interrupted, or if a check fails, preserve state for operator review. Do not automatically retry, rescan, reset, rebind or reboot. A completed playback only establishes that the requested scans completed and checked bits agreed. Before driver access verify matching live and cached PCIe identities, endpoint `1172:a149` at Gen3 ×1, BAR0, idle state, the expected V11d identity, clock startup and both DDR calibration and scratch-test results. A change from the factory image can require an operator-coordinated host reboot with FPGA power maintained. Recheck the full handoff after any transition.

## Provenance and validation

Quartus Prime Pro 26.3 Build 114 converted the released SOF using `quartus_cpf -c -q 24.0MHz -g 1.8 -n p HawkEye-V11d.sof raw.svf`. The launcher preserves the Altera notices, programming data, waits, status comparison and startup sequence. It removes the source filename and timestamp from a comment, inserts a full-mask IDCODE check before configuration and ends with a JTAG TAP reset. To reproduce the SVF offline on a licensed Quartus workstation, use a fresh output filename.

```sh
python3 -IB v11d_svf.py --convert HawkEye-V11d.sof reproduced.svf
```

| Check | Expected value |
| --- | --- |
| SOF SHA-256 | `7973e35c2442e440d48116731ebaca2688509dbb459a7d8c9c2b8d3e1a0517cb` |
| SVF SHA-256 | `8fe9adf5ff310b9eb94773254f2051dd83a03e34de6bf79f4b4ce24e6b3e42c0` |
| Quartus USERCODE | `179710C6` |
| PCIe image identifier prefix | `e03a693e80dc59b3` |

Two independent conversions produced identical release bytes. openFPGALoader 0.13.1 replayed the full configuration vector through a simulated XVC TAP. The shifted data matched the Quartus vector. Wrong IDCODE stopped before configuration and a failing configuration status stopped before startup. **The V11d SVF path has only been tested in simulation.** The two physical cold-start trials used the original SOF. No independent SVF player or physical USB transfer was tested for this addition.
