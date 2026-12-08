# P1 staged EMIF write verification

The P1 V6 fit missed Bank A setup by 0.683 ns from `return_valid` to `verify_head`. The prototype registers the classified verification valid and its matching data before advancing the readback pointer in interleaved mode. The ordinary AXI read path keeps its existing return stage. [Routed control fit](../../../../../benchmarks/hawkeye/prores-av1-1080-native-write-range-v6-fit.json)

Run both versions from the repository root with Python 3.11, Verilator, Make, and a C++ compiler. Use a new directory for `WORK`. The runner resolves the original batch adapter and EMIF dependencies from the checked P1 V6 manifest. It applies the readback change and extends the existing EMIF regression in the scratch directory. The test uses modeled DDR responses and needs no camera media, Quartus, or board access.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/p1-readback/run.py "$WORK"
```

Use `--verilator /path/to/verilator` to select an executable outside `PATH`. Both versions accepted eight verification returns on consecutive clocks and associated four injected errors with the correct write IDs. All four 256-bit and 512-bit separated and interleaved configurations preserved ordered AXI read and write responses. The separated traces matched cycle for cycle. Interleaved verification took five clocks from the last native readback to the first write completion, compared with four clocks in the control. The prototype needs a new fit to measure timing, and the independent AW admission and PCIe timing paths remain open. [Comparison receipt](comparison.json)
