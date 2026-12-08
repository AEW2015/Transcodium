# P4 registered NV12 reader addresses

The fitted ProRes LT to HEVC control missed Bank A setup by 2.761 ns from the packed coding-unit reader's `band[3]` register to the DDR address buffer. The prototype registers each plane's band base and the running address in `nv12_coding_unit_reader_window_avc4`. It advances only when the address is accepted, then repeats the last visible luma and chroma rows for padding. A prepare cycle loads the first address for each coding-unit pair. [Routed control fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-native-fit.json)

Run both versions from the repository root with Python 3.11, Verilator, Make and a C++ compiler. Use a new directory for `WORK`. The runner resolves the control reader from the checked P4 source manifest and stages the prototype in the scratch directory. The test uses synthetic DDR responses, so it needs no camera media, licensed Intel IP, Quartus or board access.

```sh
python3 loadouts/hawkeye/tests/prores-lt-functional/p4-address/run.py "$WORK"
```

Use `--verilator /path/to/verilator` if the executable is outside `PATH`. Both packed models matched all 97,920 DDR addresses and 3,133,440 unpacked coded samples under backpressure. They preserved a stalled address through late `RLAST` and error `RRESP`, drained accepted reads, and completed the next picture. The prototype added 6,548 cycles in this test, about 32.7 µs at 200 MHz. The P4 control has additional failing paths in Bank A, PCIe, and codec logic. [Packed reader comparison](packed-comparison.json)

## Original-camera board-top replay and fit deck

Prepare the P4 control and oracles with the [native board-top commands](../README.md#native-board-top-model). Set `CONTROL` to the prepared P4 project and `MOUNTED_WORKSPACE` to the host root mounted at `/workspace` in the Quartus container. Stage `CANDIDATE` in that root and choose a fresh `REPLAY` directory. The staged fit uses two Quartus compile threads and the original board constraints.

```sh
tools=loadouts/hawkeye/tests/prores-lt-functional
python3 "$tools/qualify_timing_candidate.py" p4 stage "$CONTROL" "$CANDIDATE" "$MOUNTED_WORKSPACE"
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$CANDIDATE/model-project" \
  "$ORACLE" "$ORACLE" "$REPLAY" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
```

The board-top replay delivered 12 pictures from six original UHD packets repeated twice at **31.993 fps**, with **38.578 ms** maximum simulated host latency and zero 50 ms deadline misses. All encoded bytes and both stock decoder reconstructions matched the control. The replay confirmed the running-address registers in the elaborated packed-reader instance. [Packed board-top replay](packed-native-replay.json)

From the staged `fit-project` in the licensed Quartus 26.3 container, run `quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit`. Verify the active packed reader from the synthesis report, then check final TimeQuest setup and hold across all four corners. The [physical smoke](../README.md#three-second-native-dma-smoke) uses the exact image that passes routed timing and the named Bank A, PCIe, and codec checks.

```sh
python3 "$tools/qualify_timing_candidate.py" p4 verify-elaboration \
  "$CANDIDATE/fit-project" "$SYNTHESIS_PROOF"
```

The Quartus 26.3 synthesis report also confirms the active packed-reader instance and source. [Packed synthesis receipt](packed-active-synthesis.json)

## Historical scalar-reader experiment

Use `run.py --scalar` to reproduce the isolated scalar-reader prototype. The historical whole-board experiment staged that scalar source while the P4 route elaborated the original packed reader. Its **31.994 fps**, **38.578 ms** maximum modeled latency, and exact output hashes describe the baseline packed path. Its routed image repeated the baseline Bank A, PCIe, and codec setup failures. [Scalar comparison](comparison.json) [Historical replay](native-replay.json) [Historical fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-registered-address-fit.json)
