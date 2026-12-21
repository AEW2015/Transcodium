# Native Sony AU0 decode cycle profile

The observation bind counts the entropy, arithmetic decoder, residual bridge, and pixel reconstruction states while the sealed native AU0 harness decodes all eight original slices. The harness continues to compare all reconstructed I420 samples and the CABAC bit count, range, offset, and terminate flag at each native macroblock. Slice timing is counted through the last accepted pixel. Profile counters run from the accepted slice header through the drain, so the profile and last-pixel intervals can differ by the drain time.

| Original zero-gap slice | Cycles | Residual phase | Coefficient sink wait | Bypass commands with a ready bit |
| --- | ---: | ---: | ---: | ---: |
| First VCL, MB0–3839 | 14,205,015 | 13,862,075 | 80,020 | 507,347 |
| Longest VCL, MB12000–16079 | 15,160,862 | 14,736,873 | 103,837 | 546,583 |
| Eight VCLs | 119,840,598 | 116,465,446 | 521,845 | 4,233,105 |

Residual handling occupies 97.2% of the complete zero-gap replay. The residual bridge spends 19,081,713 cycles in the registered context wait and 23,314,818 in command issue. The stall counters and component-state counts cover parallel activity. [Sealed baseline profile](sony-au0-cycle-profile-control.json)

The bypass candidate lets an accepted CABAC bypass command consume an available source bit in the same cycle. If the bit is delayed, the arithmetic decoder holds the command and waits in its existing bypass state. Both paths share the same offset and bin calculation. The replay applies this change to a private copy of the arithmetic leaf and keeps the other RTL and testbench source hashes aligned with the sealed AU0 run. The standalone arithmetic replay checks delayed bits, stalled responses, same-cycle retirement and command acceptance, and exact arithmetic state against the established Python oracle.

| Schedule | Sealed AU0 cycles | Candidate AU0 cycles | Cycles saved | Longest candidate slice |
| --- | ---: | ---: | ---: | ---: |
| Zero gaps | 119,840,598 | 115,609,721 | 4,230,877 | 14,614,611 |
| Three-cycle gaps | 121,215,792 | 116,990,644 | 4,225,148 | 14,797,025 |

Both schedules reconstruct all 12,441,600 original AU0 samples with the sealed I420 hash. The longest stalled slice bounds eight independently provisioned lanes at 8.45 modeled pictures/s at 125 MHz. The result reflects simulated cycles. Clock frequency and physical utilization require a fit. [Native bypass candidate receipt](sony-au0-cycle-profile-bypass.json) · [Standalone CABAC replay](sony-au0-fast-bypass-arithmetic.json)

## Reproduce

Prepare the verified native AU0 work directory with the [fresh-trace replay](../README.md#reproduce). The profiler reads its verified private vectors and complete capture receipt. Use new output directories.

```sh
python3 profile_sony_au0.py "$PROFILE_CONTROL" "$NATIVE_AU0_WORK" --gap 0 --verilator "$VERILATOR"
python3 profile_sony_au0.py "$PROFILE_BYPASS" "$NATIVE_AU0_WORK" \
  --candidate bypass --verilator "$VERILATOR"
python3 test_fast_bypass.py "$ARITHMETIC_WORK" --verilator "$VERILATOR"
```
