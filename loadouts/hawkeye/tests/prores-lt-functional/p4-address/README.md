# P4 registered NV12 reader addresses

The fitted ProRes LT to HEVC candidate missed Bank A setup by 2.761 ns from the coding-unit reader's `band[3]` register to the DDR address buffer. The prototype registers each plane's band base and the running address. It advances only when the address is accepted, then repeats the last visible luma and chroma rows for padding. A prepare cycle loads the first address for each coding-unit pair. [Routed control fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-native-fit.json)

Run both versions from the repository root with Python 3.11, Verilator, Make and a C++ compiler. Use a new directory for `WORK`. The runner resolves the control reader from the checked P4 source manifest and stages the prototype in the scratch directory. The test uses synthetic DDR responses, so it needs no camera media, licensed Intel IP, Quartus or board access.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/p4-address/run.py "$WORK"
```

Use `--verilator /path/to/verilator` if the executable is outside `PATH`. Both models matched all 97,920 DDR addresses and 3,133,440 coded samples under backpressure. They preserved a stalled address through late `RLAST` and error `RRESP`, drained accepted reads, and completed the next picture. The prototype added 4,681 cycles in this test, about 23.4 µs at 200 MHz. These are isolated simulation results. The prototype needs a new fit, and the P4 control has additional failing paths in Bank A, PCIe, and codec logic. [Comparison receipt](comparison.json)

## Original-camera board-top replay and fit deck

Prepare the P4 control and oracles with the [native board-top commands](../README.md#native-board-top-model). Set `CONTROL` to the prepared P4 project and `MOUNTED_WORKSPACE` to the host root mounted at `/workspace` in the Quartus container. Stage `CANDIDATE` in that root and choose a fresh `REPLAY` directory. The staged fit uses two Quartus compile threads and the original board constraints.

```sh
tools=loadouts/hawkeye/tests/prores-lt-functional
python3 "$tools/qualify_timing_candidate.py" p4 stage "$CONTROL" "$CANDIDATE" "$MOUNTED_WORKSPACE"
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$REPLAY" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The registered-address candidate replayed six distinct original UHD packets twice. The 12 HEVC I_PCM outputs and both stock decoder reconstructions matched exactly. The modeled delivery was **31.994 fps** with a **38.578 ms** maximum host latency and zero 50 ms deadline misses. The release and completion timestamps matched the control across all 12 pictures. [Board-top receipt](native-replay.json)

From the staged `fit-project` in the licensed Quartus 26.3 container, run `quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit`. The [physical smoke](../README.md#three-second-native-dma-smoke) uses the exact image that passes routed timing and the named Bank A, PCIe, and codec checks.
