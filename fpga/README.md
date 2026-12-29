# Guard mapping and routing

The frozen target is the Gen3 x4 CertusPro-NX PCIe Bridge Board, LFCPNX-100 LFG672, speed grade 9 high performance at 1.0 V. Confirm the board revision, oscillator, pinout and PCIe configuration before any use.

The [input manifest](hashes) fixes all 66 inputs of the measured Guard route. The staging script takes 53 modules directly from Guard and common RTL with the original six hardware defines prepended. It uses a separate hardware center memory wrapper. The other project files are under [inputs](inputs). Lattice-generated **pcie_ep.sv** and **pll_250.sv** must be provided separately under your own license. Their exact hashes are in the manifest. Modified or regenerated IP requires a new build qualification.

```bash
python3 -B fpga/stage.py
python3 -B fpga/stage.py --ip /path/to/local/ip
export RADIANT_ROOT=/path/to/radiant/2026.1
./fpga/map-route.sh /path/to/local/ip build/route
```

The first command checks all 64 included inputs. The second checks the full 66. The last command requires the licensed Linux Radiant tools and a fresh output directory. It maps, routes with seed 5, reports setup/hold and runs DRC. Review every warning, CDC, uncovered path and board constraint. No script here programs the device or changes kernel modules.

## Host interface

The [Linux driver](../host/cpav2.c) is specific to the lab endpoint and hardcodes its PCI address in [cpav2.h](../host/cpav2.h). The module can be compiled with matching kernel headers using `make -C host`. Review and adapt the address and device checks for your machine. Avoid binding an unrelated PCIe device. The [host client](../host/encode.py) requires a configured Guard device with the matching driver. It performs a session reset on opening and requires an unused output path. The legacy 640-wide host option is for a different design.

```bash
python3 -B host/encode.py /dev/cpav2-0000:07:00.0 input.i420 output.obu --cap 10379
```
