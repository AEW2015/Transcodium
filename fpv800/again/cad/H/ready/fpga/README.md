# CertusPro-NX synthesis and map

The target is the CertusPro-NX PCIe Bridge Rev A with `LFCPNX-100-9LFG672I`. The top module is `bridge_top_x4`. The flow runs Synplify, Radiant post-synthesis processing, and Radiant map. The recorded tool version is Radiant 2026.1.0.37.0 with Synplify and the applicable IP entitlements.

## Supply local IP

Generate the following SystemVerilog synthesis wrappers in a licensed Lattice environment. Put the two files together in a local directory and pass it to `--ip-dir`.

| File and top module | Required interface and configuration |
| --- | --- |
| `pcie_ep.sv`, `pcie_ep` | CertusPro-NX PCIe ×4 IP v3.6.0, SDQ0, Gen3 ×4, non-DMA native 128-bit Link 0 TLP interface, external differential 100 MHz PCIe reference and 250 MHz application interface. Use PCI ID `1204:9c25`, subsystem `19aa:e004`, and 4 KiB BAR0 for the bundled host path. See the `pcie_ep` instance in `rtl/bridge_top.sv` for the wrapper ports. |
| `pll_250.sv`, `pll_250` | Lattice PLL with 125 MHz input and outputs CLKOP at 250 MHz, CLKOS at 125 MHz, and CLKOS2 at 83⅓ MHz. The top connects CLKOP and CLKOS2 to the DMA and codec domains, respectively. The wrapper also provides the active-low reset and lock ports used by `rtl/bridge_top.sv`. |

Keep generated HDL and license files outside version control. The build stages copies of the two wrappers in its output directory so the staged input hashes describe the exact files used. The repository contains only the project-authored RTL and board constraints. The original CertusPro DMA support is in `rtl/dma_bar.sv`, `rtl/dma_bench.sv`, and `rtl/tlp_gearbox.sv`.

## Run

Run the following commands from the checkout root.

```sh
./fpga/build.sh preflight --ip-dir "$PWD/ip"

RADIANT_ROOT=/opt/lattice/radiant/2026.1 \
  ./fpga/build.sh map --ip-dir "$PWD/ip" --out build/map
```

Preflight checks readable inputs, the source manifest, and generated wrapper names. It does not start Radiant or validate IP entitlements. In native mode use the local Radiant license environment. If `RADIANT_ROOT` is unset the script finds the installation containing `radiantc` on PATH.

The same flow supports an existing local Radiant image.

```sh
./fpga/build.sh map --ip-dir "$PWD/ip" --out build/map \
  --docker "$RADIANT_IMAGE" --license-file "$RADIANT_LICENSE"
```

Docker mode uses the caller's UID/GID, two CPUs, a 4 GiB memory limit, and host networking for the license server. It uses the existing image without pulling. Set `RADIANT_ROOT` for its installation path if it differs from `/opt/lattice/radiant/2026.1`. The license file is mounted read-only. Omit that option if the image already has a working license configuration.

The default `fpga/clocks.ldc` declares primary clocks for post-synthesis processing. `rtl/bridge.pdc` supplies board pins, generated clocks, cross-clock path constraints, and the PCIe placement group for map. Use `--clocks FILE` and `--pdc FILE` to supply alternative local constraints for a controlled experiment. The standalone flow makes no timing-closure or hardware signoff claim for modified inputs.

Use a new output directory for each invocation. The default is `build/map`. Outputs include `build.log`, `inputs.sha256`, and implementation outputs under `certuspro-nx/impl/`.

- `dual_impl_map.udb` is the mapped input for place and route.
- `dual_impl.mrp` and `dual_impl_map.hrr` contain map and hierarchical utilization.
- `dual_impl.srr` contains the synthesis report.

The map step ends after writing the mapped database. A successful map establishes resource fit and netlist generation. Place and route and routed timing are separate steps.

## Place, route and generate a bitstream

Use a fresh destination for every placement seed. Native runs use the Radiant tools on PATH or the RADIANT_ROOT installation.

    ./fpga/route.sh build/map build/route --seed 5

Docker mode accepts the same --docker IMAGE and --license-file FILE options as the map command. It limits each tool to two CPUs and 6 GiB. The script checks the staged inputs and runs PAR, timing, DRC and bitgen in order. It stops on reported unrouted connections, dropped constraints, timing or pulse width errors, missing timing corners, reduced constraint coverage and DRC failures. A successful run writes build/route/routed.bit. The script never loads the bitstream.

To inspect timing separately run python3 fpga/check_timing.py build/route. Treat this as a first check. Review actual paths, unconstrained endpoints, clock-domain crossings, memory timing and placement before hardware use.
