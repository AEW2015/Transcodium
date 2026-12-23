# Radiant IP inputs

The project RTL calls three Lattice components. This directory keeps the two IPGEN configuration files and the reference PLL settings in [generate.py](generate.py). The checked-in design [map Tcl](../cad/H/radio/fpga/map.tcl) runs synthesis and mapping after IP generation.

| Component | Release | Local input |
|---|---|---|
| F and H PCIe endpoint | Lattice PCIe x4 v3.6.0, Gen3 ×4, 100 MHz reference, native TLP | [pcie_ep.json](pcie_ep.json) and the unpacked `latticesemi.com_pcie_x4_3.6.0.ipk` |
| F and H application PLL | PLL v1.9.0 with 125 MHz input, 250 MHz DMA and 83⅓ MHz codec | PCIe package `testbench/NON_DMA/pll_250.sv` plus the clock settings in `pll()` |
| H memory controller | Lattice memory controller v2.5.0, LPDDR4, 533 MHz command clock, 32 data pins, 256-bit AXI4 | [lpddr4_mc.json](lpddr4_mc.json) and the unpacked `latticesemi.com_memory_controller_2.5.0` package |

The PCIe IPK used on the bench has SHA-256 `a4e19f93a55a3e8c151fc811aeee21d3f43bd44d4c96e6e41790f5b044272ee9`. Supply local package directories containing each package's `metadata.xml`. No separate PLL configuration file was used. Both variants enable CLKOS2. F keeps CLKOS at 125 MHz. H sets CLKOS to 62.5 MHz for APB. The script also applies the original PCIe ASPM parameter spelling. Both resulting PLL files must match the tested hashes exactly.

From the repository root, point these environment variables at the local extracted IP packages. These example paths are specific to the original bench.

```bash
export FPV800_PCIE="$HOME/lattice-routes/certus-lpc7.4sDfkq7n/lpc7-control/vendor"
export FPV800_LPDDR4="$HOME/lattice/examples/certuspro-nx-pcie/lpddr4_tester/vendor_ip/latticesemi.com_memory_controller_2.5.0"
./build-fpv800.sh preflight --generate
./build-fpv800.sh build --generate
```

For an F-only build add `--design F` and omit the LPDDR4 directory. Use the [default frozen-input build](../reproduce/README.md) to reproduce the exact archived vendor source bytes. Regeneration can change timestamps and protected vendor file contents. The script checks the configuration, package metadata, public PCIe parameters, LPDDR4 port definitions and both PLL variants. Final acceptance still requires the same FPGA configuration bytes and timing signatures as the original hardware test.
