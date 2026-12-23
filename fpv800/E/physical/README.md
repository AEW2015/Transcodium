# LPDDR4 physical integration for G and H

The board target is the CertusPro-NX PCIe Bridge Rev A with LFCPNX-100-9LFG672I and on-board LPDDR4 U6. Both variants use the same physical wrapper. G sends collocated reference reads to the memory engine. H sends motion-cache pair reads. Both store two complete alternating references in FPGA-attached DRAM. PCIe carries native inputs, encoder output and observations. There is no host reference channel in this design.

## Reproduce

Run from `fpv800`. `G/generate.sh` creates the industrial LPDDR4 controller in the local Radiant installation. The private build trees rely on generated Lattice files, the PCIe reference and the existing board tester. The generated IP implementation stays local. The exact IP configuration is checked against `~/lattice/examples/certuspro-nx-pcie/lpddr4_tester/lpddr4_mc_533mhz_ref.cfg.json`. The installed controller is version 2.5.0. A build license does not establish permission for production deployment.

```sh
python3 -B G/board.py
python3 -B H/board.py
# The following checks read existing outputs, with no tool or device access
# beyond local Python, tclsh, the tester, generated IP and the project files.
python3 -B E/physical/audit.py G/build/map2/inputs
python3 -B E/physical/audit.py H/build/map/inputs
python3 -B G/audit.py --map G/build/map2
python3 -B G/audit.py --map H/build/map
# Supply the actual completed route directory for the desired stage.
python3 -B G/audit.py --map G/build/map2 G/build/route5 --before-drc
python3 -B G/audit.py --map G/build/map2 G/build/route5
```

`G/board.py` applies `E/adapter/stage.py`, then `E/physical/stage.py <private/staged/rtl> --shared-clock --strict-pdc`. H copies this stage and substitutes its motion codec, cache and AXI master. The two switches reproduce the proposed physical clocking. Earlier switches are retained to explain failed experiments. The original tester clock plan in `G/build/map` required two OSCA instances on a one-oscillator device. The shared-clock experiment in `G/build/map1` fitted, but lost five constraints. Radiant accepted an invalidated clock name during parsing and dropped it during mapping. The second experiment also lacked the three controller uncertainty declarations.

## Clock and reset review

* AB19 and AB18 supply the 100 MHz differential reference. The industrial controller uses a separate PLL. The generated edge clock multiplies by 16 and divides by three for 533⅓ MHz. ECLKDIV divides that clock by four for a nominal 133⅓ MHz controller clock. Keep 0.150 ns setup uncertainty for `eclk_w`, 0.250 ns for `clkop_o` and 0.250 ns for `sclk_o`. These declarations come directly from `lpddr4_mc/eval/constraint.pdc` as required in FPGA-IPUG-02127-2.2 §7.2.2.2.
* The PCIe application PLL uses P24 at 125 MHz. Its outputs are 250 MHz DMA and 83⅓ MHz CLKOS2 for the encoder, AXI master, controller local AXI port and APB sequencer. The board's dedicated OSCA remains assigned to the PCIe LMMI path. An inherited comment about 90 MHz in `clocks.ldc` describes the rejected tester-only clock plan. In the shared implementation the 90 MHz user PLL and oscillator are absent.
* The controller's local AXI option is enabled. The AXI clock is independent of the internal DRAM clock. The APB supported interval is 50–125 MHz. Table 4.1 of FPGA-IPUG-02127-2.2 does not specify a separate AXI frequency interval. The 256-bit port at 83⅓ MHz has an ideal per-direction payload ceiling of 2.667 GB/s before AXI handshakes, arbitration, refresh or backpressure. See [engine traffic and stall accounting](../ddr/README.md) for byte counts. Neither these rates nor simulation establish board throughput.
* The wrapper asserts controller reset on the board reset button, PERST, lost application PLL lock or lost application reset release. AXI and controller clocks independently release four reset stages. An eight-stage APB holdoff from both releases enforces the five APB-clock minimum after controller reset deassertion. PCIe frame sessions do not intentionally retrain DRAM.
* The tester APB sequencer requires PLL lock, waits for PHY readiness, writes full training enable and releases the training engine. Its long polling interval is about 101 ms at CLKOS2, with earlier polling on initialization. The AXI gate requires APB completion, all five status flags, zero training error bits, live init completion and PLL lock. A late training error or loss of qualification after the engine has been online is a sticky fault.
* `strict.py` attaches the codec generated clock to the CLKOS2 pin because synthesis promotes the old net name to top-level `axi_clk`. The controller's scoped APB reset destination uses the scalar flop emitted by Synplify. Both original 2 ns APB timing budgets remain. Three first-stage asynchronous status inputs and the corresponding APB status synchronizers retain their dedicated exceptions. The synchronous APB predicate is timed normally. The board tester's PHY reset exceptions target only the specified hard I/O RST pins.

## Review gates

`audit.py` checks the input manifest, encrypted implementation against the local generated controller, APB source, all 31 AXI fields through five levels, and actual Tcl-expanded board constraints. It checks the 51 DDR ports against the independent tester pin table and reserves all six negative balls. `PASS_INPUTS_ONLY` concerns submitted inputs. The two requested slew rate overrides for CK and CS follow the board tester.

`report.py` adds the reviewed board interface hashes, complete device and resource counts, map diagnostics, constraint-drop totals and physical clock drivers. With a route directory it checks the actual source database digest, PAR and pin reports, bank voltages, differential companions, STA at both industrial setup corners and the cold hold corner, named synchronizer endpoints, CDC listings and uncovered connections. Every positive MPW error is an issue. Version-specific unknowns in the first real routed report require review. `G/audit.py` adds the codec, sender and control provenance tests. A map-only pass makes no timing claim.

The standalone tester documents a previous PHY write-clock MPW report at 1.874 ns against a target of 1.875 ns in its own build, plus a reference routing warning. This history is a diagnostic lead. It grants no waiver for this design. Board results need successful training, exact DRAM readback, valid decoded frames and measured pacing. Simulations against a behavioral AXI target do not validate board training or the LPDDR4 signal path.

### Mapper observations

`G/build/map2` mapped with 40,342 LUT4s, 28,441 slice registers, 102 block RAMs, one large RAM, 76.5 logical 18×18 multipliers and 16 accumulators. `H/build/map` mapped with 45,540 LUT4s, 33,957 slice registers, 147 block RAMs, one large RAM, 77 logical 18×18 multipliers and 16 accumulators. Each mapping reported 79 warnings, no criticals and no errors. The physical count was one oscillator, two PLLs, four DQS groups, a DDR DLL, an edge-clock synchronizer and an edge-clock divider. Radiant reported ignored `async_reg` attributes. The final endpoint and synchronization checks still matter.

Radiant removed precisely two generated constraints for the controller PLL's unused `clkop_o` output. The only references in the synthesized netlist were the declaration and driver. The mapped clock inventory contained no clock driven by that pin. `report.py` accepts this case only when those references, both removed constraints, all associated warnings, the two dropped-constraint totals and the lack of a mapped load agree. It rejects extra constraints, new consumers or an unexplained clock appearing in STA. The active edge and system clocks retain their uncertainties. The PCIe application's distinct CLKOP output drives DMA and remains timed.

G seed 7 also reports PAR warning 71241014. AB19 is physically wired to the board DDR reference. It is a primary-clock input outside the selected PLL's dedicated input assignment. Reassigning the source to a different ball in PDC would lose the reference. Preserve the board assignment, report the residual routing risk, and check training and data on hardware.

Run `python3 -B E/physical/test.py` with these artifacts present to exercise both input variants and negative checks for pin, clock, CDC, width and dropped-constraint changes.

### I/O review and K correction

Read [G evidence](G-io.json), [H evidence](H-io.json) and [K input declarations](inputs-K.json). The first two seed 7 PAD files match the independent 51-port DDR table, all six differential partner balls, the 26 SDQ0 x4 ports and board bank voltages. Their data attributes do **not** match the controller configuration. Each PAD identifies all 40 data, mask and strobe buffers as 10 mA, MED slew, termination OFF. The generated controller LDC requested DRIVE=8, FAST and TERMINATION=60. The tester-derived PDC subsequently restates only the I/O type on these 40 pads. The first preflight treated the declarations as an attribute merge. The physical results showed that was insufficient. The checker now verifies each full declaration plus the implemented PAD report and flags both earlier configurations.

The installed tester and industrial variant both request the same controller I/O settings. The local FPGA-IPUG-02127-2.2 guide, Tables 3.10 and 3.13, distinguishes controller-side termination from memory-side mode-register ODT and SoC calibration. The default FPGA termination is 60 Ω. The selectable values range from 40 to 120 Ω. OFF is absent from the controller's listed choices. The drive setting is represented by Radiant's DRIVE field. Do not infer a measured output impedance from the drive field.

The synthesized G and H wrappers use 40 bidirectional BB instances exposing only B, I, O and T, for physical pad, data, readback and tristate. Neither these pins nor the tester APB training sequence provide an explicit control for replacing the static I/O attributes. Section 2.4.1.5 describes voltage-reference training. Timing, VREF and memory-side calibration do not establish actual controller-side pad termination. The local Lesson 10 tester notes record full readback at 150 MHz AXI and 90 MHz APB for a separate commercial-part IPX flow. Its PAD report is unavailable. That previous test cannot qualify an industrial direct-map build. Recheck signal integrity and board conditions before field use.

K retains G's physical top and extends the codec input formats. After staging, the following opt-in command repeats every configured data attribute and both CK/CS slew rates in the final PDC. K's board script already runs it. The change is five lines in a private generated tree and leaves clock paths, timing budgets and ball assignments unchanged.

```sh
# For a fresh private strict stage only, before hashing
python3 -B E/physical/io_override.py /path/to/staged/rtl
# Inspect a mapping snapshot, then inspect the implemented pad report
python3 -B E/physical/audit.py K/build/map/inputs
python3 -B E/physical/io_evidence.py --map K/build/map K/build/route7
```

The initial K input check found 40 complete data declarations, with no conflicting second values. This establishes the **submitted settings**. A future PAD must confirm all 40 physical buffers, particularly termination, before relying on them. Use the complete signoff review for timing, MPW and coverage. Require successful training and exact traffic readback in a board test before reporting operational LPDDR4.
