# Clock and reset revisions for the LPDDR4 builds

These are opt-in stages. The original G, H and K snapshots remain unchanged. All paths below start at `fpv800`. The map and timing reviews read files only.

## Diagnosis

[Seed 7 timing](G7-violations.json) placed eight sequencer reset pins on a spurious phase relationship between the controller clock and application PLL. The controller uses AB19 at 100 MHz. Its PLL produces 533⅓ MHz and an edge-clock divider produces 133⅓ MHz. P24 at 125 MHz feeds the independent application PLL. The two oscillators have no defined phase relationship, including when both happen to be at nominal frequency.

The G route also exposed actual DMA logic delays. The worst hot path to the telemetry bank had 3.501 ns of EBR clock-to-output delay plus 1.185 ns of interconnect in a 4 ns clock period. The worst BAR address-to-data path traversed seven logic levels. Those paths require implementation changes and remain timed. See the separate [DMA experiment](../dma/) and the [G timing audit](G7-sta.json). [K](K-io.json) and [H](H2-io.json) pad reports confirmed all 40 data, mask and strobe settings at 8 mA, FAST and 60 Ω on the corrected I/O variants.

## What changed

* The release variant uses the [local telemetry reset revision](../release/prepare.py) and `stage.py`. Only the four named LSR pins of the system-clock reset chain from DMA reset Q and the eight named LSR pins of the APB holdoff chain from system release Q receive new false paths. This follows the reset pattern in the vendor example PDC and the IP's own reset synchronizers. Each chain is asynchronously cleared with a constant one shifted in at the receiving clock. No functional DF input or payload register is excepted. Normal data timing remains on the shift stages and their downstream loads.
* The generated SDC supplies 5 ns distributed-RAM output limits for the AXI read command, read data, write command and write data FIFOs. The write-response ID FIFO has one DPR16X4 and four enabled capture registers. All four write pointer bits and all four read pointer bits use two-stage Gray synchronization. The new 5 ns datapath-only bound is limited to WDO outputs and output-bank DF inputs of that single instance. Its payload remains constrained. Radiant separately generates limits of 10.8 ns and 6.75 ns to the first Gray synchronization stages.
* The dedicated APB variant uses `apb.py` to clone the release tree plus the two required IP sources. The application PLL's unused CLKOS changes from divide-by-12 to divide-by-24, with both its divider and zero-phase post-divider shift encoded as 23. The 1.5 GHz VCO, 250 MHz CLKOP and 83⅓ MHz CLKOS2 remain unchanged. APB uses 62.5 MHz, giving a 16 ns period for the 15.4 ns PLL LMMICLK minimum. The PCIe LMMI oscillator is below the controller's supported APB range of 50 to 125 MHz. APB reset releases through four local stages, then the sequencer waits for both APB and controller releases through an eight-stage shift. The APB completion bit is registered in that clock and sampled through three AXI-domain registers. The related-clock path remains timed. No MPW check is disabled.
* The optional DMA variant takes the dedicated APB variant and adds the separately verified, distributed statistics FIFO and BAR decode. Only the exact reviewed DMA and result FIFO source pair can select this branch.

## Evidence and limits

The board tester's local FPGA-IPUG-02127-2.2 guide describes APB requirements in Table 4.1, DQ feedback during write leveling in §2.4.1.2, and the DDR I/O constraint methodology in §7.2.2. The vendor leaves DDR input and output delays unspecified because the interface uses dedicated routing and end-to-end skew calibration. [Coverage evidence](G7-coverage.json) compares the tester's generated SDC and LDC to the industrial IP, permitting only the commercial-to-industrial part and operating-condition substitutions. The tester source and guide are available. Its original implementation database and timing report were absent, so this comparison cannot establish its historical coverage count.

For the release review, `phy.py` checks all 32 input delay and IDDR primitives, the four strobe groups, the DQ write-leveling bus and the full training command. It enumerates 257 uncovered DDR terminals individually with multiplicity. Of these, 225 are interface, buffer or dedicated PHY terms. The other 32 are write-leveling feedback inputs in the vendor controller. They lack numerical timing margins. All other uncovered entries must match the previous PCIe inventory, including an explicitly verified name change on the two inputs of the active-low reset LUT. The checker rejects an added or missing connection, including one with the same count but a different pin. There is no global clock-group or coverage-percentage waiver. Hardware training, exact readback and repeatability under operating conditions remain essential.

## Reproduction

Use only a fresh, private release tree created by the release preparation script. The stage refuses to append a second time. H uses the same commands with the architecture letter replaced. For the APB build, pass the private `K/build/apb/ip` directory to the build script.

```sh
python3 -B E/physical/cdc/stage.py K/build/release/rtl --dry-run
python3 -B E/physical/cdc/stage.py K/build/release/rtl
python3 -B E/physical/cdc/apb.py K/build/release K/build/apb

# Existing artifact checks
python3 -B E/physical/test.py
python3 -B E/physical/cdc/test.py
python3 -B E/physical/cdc/coverage.py --map G/build/map2 G/build/route7
python3 -B E/physical/diagnose.py G/build/route7
python3 -B G/audit.py --map K/build/map3
python3 -B G/audit.py --map K/build/map4
python3 -B G/audit.py --map K/build/map5
```

Add a corresponding route directory and `--before-drc` for the full pre-DRC timing review. Omit the flag for the DRC and bitstream checks. A successful map only verifies the implementation inputs and mapped netlist. Measured setup, hold and pulse width must be checked in the routed timing report.

## Recorded checks

The independent [H seed 7 coverage set](H7-coverage.json) agrees exactly with G across the 257 DDR terminals. [H timing failures](H7-violations.json) included DMA reset fanout and receive/transfer logic as well as the rejected asynchronous relationships. [K map4 timing estimates](K4-estimate.json) retained all 40 reviewed setup pins and 28 hold pins. Their minimum slacks were +3.398, +3.393 and +0.312 ns for hot setup, cold setup and cold hold respectively. The local APB pulse-width model reports a 15.4 ns minimum at both setup corners, below the new 16 ns target. K map4 had 2,142 and 2,401 failed **pre-route** setup endpoints elsewhere. These estimates cannot establish routing results.

The [map5 statistics check](stats.json) verifies all 256 distributed memory data bits, their 256 local output registers and 21 BAR decode registers on both K and H. The DMA changes use the exact inputs tested by the [DMA simulation](../dma/README.md).

```sh
python3 -B E/physical/cdc/coverage.py --map H/build/map H/build/route7
python3 -B E/physical/cdc/estimate.py K/build/map4-estimate/estimate.twr
python3 -B E/physical/cdc/stats.py K/build/map5 H/build/map5
```
