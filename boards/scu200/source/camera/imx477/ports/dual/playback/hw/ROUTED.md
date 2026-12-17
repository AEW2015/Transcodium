# SCU200 yuy8 implementation

The Rev B Gen3 ×4 replay shell routed under Vivado 2026.2 build 6713330 for xcsu200p-sbva1024-2-e. The [staged source digests](vivado/routed.sha256) include the imported camera, codec, memory and PCIe logic. Run `sha256sum -c /path/to/vivado/routed.sha256` from the staged build root to compare with this run.

| Routed hierarchy | LUTs | Registers | BRAM36 equivalents | DSPs |
|---|---:|---:|---:|---:|
| Full diagnostic | 40,936 | 42,239 | 136.5 | 135 |
| Dual encoder with planarizer, ingress and pairing | 22,288 | 20,289 | 114.5 | 135 |
| AV1 core | 13,021 | 13,184 | 51.5 | 81 |
| AV2 core | 6,503 | 5,653 | 59 | 54 |
| PCIe queue and DDR mover | 14,169 | 12,519 | 0 | 0 |

The core rows are nested inside the dual-encoder row. The full image uses 41.00% of LUTs, 21.15% of registers, 71.09% of block RAM, 35.16% of DSPs and zero UltraRAM. This diagnostic build targets the SCU200 only.

At 187.5 MHz codec and 125 MHz PCIe clocks the final timing report shows +0.525 ns setup, +0.010 ns hold and 0.000 ns pulse-width slack with zero failing endpoints. The minimum bus-skew margin was +4.442 ns. All 90,485 routable nets routed. The project report check found no DRC errors or critical warnings. Warnings remain. Vivado identified 1,120 CDC-15 clock-enable paths in the vendor debug, FIFO, SmartConnect and PCIe logic. The methodology report also flagged paths originating in the PCIe hard block and the external reset input delay. Review these separately from the constrained timing summary.

The generated 7,299,408-byte `codec_shell.pdi` has SHA-256 `9e8cd7a447d5f8213ea0e46aa7c83e0b7cfcf25876a844d6a25bc6b62e80f8d2`. The full board image has no camera receiver. The encoder anchor storage is still on chip.

## Board startup

The first warm programming attempts after the cam8 image ended with Xicom 50-202, DONE low and JTAG status `0x52703d815389`. Changing the JTAG rate from 10 to 6 MHz did not resolve the failure. The prior cam8 image loaded and restored Gen3 ×4 during a control test. The same yuy8 image then reproduced the failure. This matches [AMD Answer Record 000040982](https://adaptivesupport.amd.com/s/article/000040982?language=en_US). Detach the idle driver and cold power-cycle the SCU200 when transitioning from a non-LPDDR image. Load the LPDDR replay PDI first after power returns.

The same replay PDI loaded successfully on the first attempt after the board power cycle. JTAG reported DONE high. PCIe returned at Gen3 ×4. The native driver identified queue signature `0x53435003`, input format `yuy8`, depth 2, input capacity 4,147,200 bytes and result capacity 4,194,304 bytes. The first three Washington coast pictures returned the exact expected raw pixels. The two three-frame IVF files, decoded visible hashes and VMAF values matched the staged RTL run.

## Offline verification

The staged hardware adapter passed early-last and invalid-byte-mask tests, then reproduced the raw pixels and native payloads of three Calvillo pictures and nine coast pictures byte for byte under randomized stalls. The coastal pictures included a key and two consecutive inter frames decoded by libdav1d and stock AVM v1.0.0. The independent transport simulation passed three full-size jobs using modeled PCIe and AXI endpoints. These tests are independent of physical board operation.
