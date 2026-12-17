# Drone 3 implementation on the SCU200 Rev B

Vivado 2026.2 build 6713330 implemented the [staged sources](vivado/drone3.sha256) for xcsu200p-sbva1024-2-e on 17 December 2026. The replay shell uses a 125 MHz Gen3 ×4 PCIe endpoint and a 187.5 MHz codec clock. These resources cover the SCU200 diagnostic with LPDDR5 input and paired readback. SU45P and J31 camera builds require their own implementation runs.

## Routed hierarchy

| Scope | LUTs | Registers | BRAM36 equivalents | DSPs |
|---|---:|---:|---:|---:|
| Complete image | 41,315 | 43,121 | 157.5 | 137 |
| Dual path including input and pairing | 22,594 | 21,171 | 135.5 | 137 |
| AV1 Event | 13,440 | 14,057 | 56.5 | 83 |
| AV2 Pilot | 6,593 | 5,658 | 75 | 54 |

The complete image includes the dual path, which includes both encoders. Device utilization was 41.38% LUTs, 21.60% registers, 82.03% block RAM, 35.68% DSPs and zero UltraRAM. Compared with [Drone 2](DRONE2-ROUTED.md), the full design used 73 fewer LUTs, 55 more registers and 16 more BRAM36 equivalents. The increase in RAM was confined to AV2. Its exception store grew from 32 to 96 KiB.

## Timing and methodology

The final timing report showed setup slack +0.225 ns, hold slack +0.010 ns and pulse-width slack 0.000 ns. There were zero failing endpoints, minimum bus-skew slack +4.638 ns, and 91,537 fully routed nets out of 91,537. The final design-rule check reported no critical warnings or errors.

The separate methodology review found the same open warnings as Drone 2. The following items remain relevant for production signoff.

| Check | Evidence and outstanding work |
|---|---|
| TIMING-16 | All 1,000 reported start pins were PCIe hard block CORECLK. The first reported pair met its explicit maximum-delay check by 2.999 ns. Review the rest of the class separately. |
| TIMING-18 | One warning. The checkpoint check found no input delay on resetn and sys_rst_n. The detailed sys_rst_n path ended at an asynchronous clear with no path group. Confirm board reset requirements. |
| TIMING-9 and CDC-15 | One unknown crossing and 1,120 clock-enable crossings remain for CDC review. |
| LUTAR-1 and CLKC-56 | Review 12 LUT-driven asynchronous resets and one clock placement advisory. |
| BD 41-759 | Block design generation flagged the unused raw camera interface inputs three times. The camera overlap mover is disabled for this replay shell. The same pins appear in the Drone 2 build. |

The checkpoint review identified zero unconstrained internal endpoints. The merged constraints included codec_clock_bridge.xdc and lpddr_calibration_gate.xdc. No timing exceptions or waivers were added for this build.

## Board verification

The 7,299,408-byte image had SHA-256 `0b26ec51bac0d4579d63c49c1b979079f31ba220cf68e64d2c6a2c7c79337ce0`. The volatile 10 MHz JTAG load set DONE high. The link returned at Gen3 ×4 and the existing queued driver bound successfully. Flash remained unchanged.

The adapter simulation reproduced the Calvillo raw pixels and both 30-frame packet sequences under randomized stalls. The physical startup test returned three exact coastal frames at 30 Hz. Five separately initialized hardware excerpts then matched both independent simulated IVF files byte for byte, covering 150 pairs. These verification pictures are excluded from the [full-flight measurements](../DRONE3.md).
