# SCU200 Drone 2 implementation

The Rev B replay image was built from the [staged source manifest](vivado/drone2.sha256) in Vivado 2026.2 build 6713330 for xcsu200p-sbva1024-2-e. Run the [Drone 2 procedure](../DRONE2.md#reproduction) to regenerate the staged RTL. The diagnostic uses PCIe Gen3 ×4 at 125 MHz, a 187.5 MHz codec clock and rolling LPDDR5 replay and readback slots. The two prediction stores remain on chip. This image excludes the J31 camera. Its resources describe the SCU200 diagnostic only.

## Routed utilization

| Hierarchy | LUTs | Registers | BRAM36 equivalents | DSPs |
|---|---:|---:|---:|---:|
| Full image | 41,388 | 43,066 | 141.5 | 137 |
| Dual path including planarizer, ingress and pairing | 22,663 | 21,116 | 119.5 | 137 |
| AV1 core | 13,597 | 14,010 | 56.5 | 83 |
| AV2 core | 6,502 | 5,655 | 59 | 54 |

The core rows are included in the dual path. Overall use was 41.45% LUTs, 21.57% registers, 73.70% BRAM, 35.68% DSPs and zero UltraRAM. Relative to [Drone 1](ROUTED.md), the full design added 452 LUTs, 827 registers, five BRAM36 equivalents and two DSPs.

## Timing and warnings

The routed summary reported +0.616 ns setup, +0.010 ns hold and 0.000 ns pulse-width slack with zero failing endpoints. Minimum bus-skew slack was +4.629 ns. All 91,683 routable nets completed. The final DRC had no errors or critical warnings.

The same methodology warnings as in the earlier shell remain. All 1,000 TIMING-16 paths in the report originate at the PCIe hard block. A targeted maximum-delay check of the first pair reported +3.000 ns. This does not close the entire class. The reset input delay warning, one unknown crossing warning, 12 asynchronous reset warnings and one clock placement advisory remain open. The CDC report lists 1,120 CDC-15 clock-enable paths. A separate check found no unconstrained internal endpoints and identified missing input delays on resetn and sys_rst_n. No waivers or timing changes were made. The two module-scoped XDC files flagged during isolated synthesis were read on their intended instances during implementation and appear in the merged constraints.

## Physical load

The 7,299,408-byte image has SHA-256 `18b9a77bebc00c2518d366560501f1a8b04e5e391af29d840c8d3ea0c24665df`. A volatile JTAG load succeeded with DONE high. The host verified Gen3 ×4, the expected BAR and CPR8 profile `0x80380980`. Flash was unchanged. Five independent 30-frame tests on the board matched the AXI simulation byte for byte for both codecs. The 150 pictures and three startup pictures are separate from the full-flight measurements.
