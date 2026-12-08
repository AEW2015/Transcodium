# P4 registered NV12 reader addresses

The fitted ProRes LT to HEVC candidate missed Bank A setup by 2.761 ns from the coding-unit reader's `band[3]` register to the DDR address buffer. The prototype registers each plane's band base and the running address. It advances only when the address is accepted, then repeats the last visible luma and chroma rows for padding. A prepare cycle loads the first address for each coding-unit pair. [Routed control fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-native-fit.json)

Run both versions from the repository root with Python 3.11, Verilator, Make and a C++ compiler. Use a new directory for `WORK`. The runner resolves the control reader from the checked P4 source manifest and stages the prototype in the scratch directory. The test uses synthetic DDR responses, so it needs no camera media, licensed Intel IP, Quartus or board access.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/p4-address/run.py "$WORK"
```

Use `--verilator /path/to/verilator` if the executable is outside `PATH`. Both models matched all 97,920 DDR addresses and 3,133,440 coded samples under backpressure. They preserved a stalled address through late `RLAST` and error `RRESP`, drained accepted reads, and completed the next picture. The prototype added 4,681 cycles in this test, about 23.4 µs at 200 MHz. These are isolated simulation results. The prototype needs a new fit, and the P4 control has additional failing paths in Bank A, PCIe, and codec logic. [Comparison receipt](comparison.json)
