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

The full active-reader fit improved Bank A setup from −2.761 ns to −1.190 ns. The worst Bank A path now starts at the C2H command FIFO and crosses the shared read-arbitration logic into the reader's prefetch state. PCIe setup was −0.336 ns and codec setup was −0.511 ns. The image remains pending timing closure before hardware testing. [Packed routed fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-packed-address-fit.json)

## Registered native DMA command paths

The C2H experiment captures each asynchronous FIFO descriptor in the memory clock domain, reserves capacity for all return beats, and holds a registered AR offer until the arbiter accepts it. Both versions passed the one- through eight-beat cases, with 20 addresses, 75 checked responses, stalled AR and R channels, five protocol faults, and reset recovery. The C2H-only board-top replay delivered 12 exact outputs at **31.994 fps** with **38.712 ms** maximum modeled latency and zero 50 ms deadline misses. The revised memory-side registers are present in the model and the C2H instance is present in Quartus synthesis. [C2H directed test](c2h-ar-comparison.json) [C2H board-top replay](c2h-ar-native-replay.json) [Model elaboration](c2h-ar-active-model.json) [Synthesis elaboration](c2h-ar-active-synthesis.json)

The H2C experiment uses the request size captured when PCIe accepts a read. It validates each subsequent completion against that size. Both versions passed 256-byte requests with full and split completions, a partially filled final DDR word, the existing lease and bounds checks, and fault cases. The 4,096-byte transfer took 5,965 cycles in both variants. [H2C directed test](h2c-issued-length-comparison.json)

Use the staged packed-address P4 candidate as `PACKED`. Choose fresh paths for the two directed test outputs, the combined candidate, and the board-top replay. Omit `--h2c-issued-length` to regenerate the separate C2H-only candidate.

```sh
python3 "$tools/p4-address/run_c2h_ar.py" "$PACKED/model-project" "$C2H_DIRECTED"
python3 "$tools/p4-address/run_h2c_issued_length.py" "$PACKED/model-project" "$H2C_DIRECTED"
python3 "$tools/p4-address/stage_c2h_ar.py" stage "$PACKED" "$TRANSPORT" --h2c-issued-length
python3 "$tools/qualify_timing_candidate.py" p4 replay "$CONTROL" "$TRANSPORT/model-project" \
  "$ORACLE" "$ORACLE" "$TRANSPORT/board-top-replay" --ffmpeg "$FFMPEG" --dec265 "$DEC265"
python3 "$tools/p4-address/stage_c2h_ar.py" verify-model "$TRANSPORT" "$TRANSPORT_MODEL_PROOF"
python3 "$tools/p4-address/stage_c2h_ar.py" verify-synthesis "$TRANSPORT" "$TRANSPORT_SYNTHESIS_PROOF"
```

The routed DMA-command revision removed the former C2H FIFO-output path into the reader prefetch state. The registered AR offer into that state had +1.011 ns minimum setup slack across four corners. The H2C packet-half check reached +0.043 ns. The remaining worst global paths were the Bank A write ID RAM into the codec bridge B-channel FIFO at −1.450 ns, the writer backpressure into a vertical IDCT enable at −1.222 ns, and the PCIe C2H length into the read-state register at −0.361 ns. The named Bank A read address, read return, and C2H checks also missed setup. This routed image has no physical run. [DMA-command routed fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-dma-command-fit.json)

## Historical scalar-reader experiment

Use `run.py --scalar` to reproduce the isolated scalar-reader prototype. The historical whole-board experiment staged that scalar source while the P4 route elaborated the original packed reader. Its **31.994 fps**, **38.578 ms** maximum modeled latency, and exact output hashes describe the baseline packed path. Its routed image repeated the baseline Bank A, PCIe, and codec setup failures. [Scalar comparison](comparison.json) [Historical replay](native-replay.json) [Historical fit](../../../../../benchmarks/hawkeye/blackmagic-lt-p4-registered-address-fit.json)

## C2H core range admission

The 2698 routed fit reported −0.361 ns from the held lease length through two carry chains into the PCIe read state. The candidate converts host span and address capacity into aligned payload budgets before comparing the original length. The host span reserves four marker bytes. A 32-byte-aligned host base leaves room for those bytes in its final aligned marker slot. The transfer length, posted marker address, state sequence and watchdog behavior use the existing implementation.

The budget formulas matched the original over 4,200,378 boundary and sampled combinations. Both RTL variants completed the existing posted-write byte and lease checks, including odd payload tails and error quarantine. The directed comparison also rejects a span smaller than the marker and overflow at the last aligned host address. [Range admission comparison](c2h-range-comparison.json)

```sh
python3 "$tools/p4-address/test_c2h_range.py" "$DIRECTED" --verilator "$VERILATOR"
python3 "$tools/p4-address/stage_c2h_range.py" "$P4_CONTROL_VARIANT" "$RANGE_CANDIDATE"
```
