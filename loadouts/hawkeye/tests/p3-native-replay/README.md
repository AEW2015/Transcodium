# HawkEye P3 native ProRes-to-AVC replay

The mixed scenario sends six held-out and six high-detail ProRes pictures through the two-slot 1080p ProRes-to-AVC I_PCM board model. It checks an absolute 32 Hz release grid, ordered frame and DDR fences, native PCIe transfer boundaries, complete slot retirement, and byte-exact 1920 × 1080 output. The fault scenario injects a memory verification error, checks zero-byte failure and drained write debt, then retries the same slot under a fresh tag and checks the corrected capture.

## Supply the exact fixture

The [fixture manifest](fixture-manifest.json) gives the exact ProRes input and AVC output byte counts and SHA-256 for all 12 pictures in order. Supply those assets in a directory with `frame-0.prores` through `frame-11.prores` and `frame-0.h264` through `frame-11.h264`. Indexes 0–5 are the held-out group, and 6–11 are the high-detail group. The run checks every file and both concatenated streams before compilation. It derives the fault retry oracle from the pinned alternate IDR prefix in the prepared project and the supplied first high-detail AVC oracle. The media and oracles are supplied separately.

## Prepare and run

Use Python 3.11 or newer, Verilator with timing support, Make, a C++ toolchain, and FFmpeg. The test uses the simulation support shared with [the HEVC native replay](../hevc-native-replay/README.md). Set `REPO` to the checkout, `ASSETS` to the checked external asset directory from the [Quartus preparation instructions](../../quartus/README.md), `FIXTURE` to the 12-picture directory, and `RUN` to a work directory. Use absolute paths with new project and test output subdirectories.

```sh
tests="$REPO/loadouts/hawkeye/tests/p3-native-replay"
quartus="$REPO/loadouts/hawkeye/quartus"
python3 "$quartus/prepare.py" --profile prores-avc-1080p-native-duplex "$ASSETS" "$RUN/p3-project"
python3 "$tests/run.py" --fixture "$FIXTURE" --mode mixed run "$RUN/p3-project" "$RUN/mixed"
python3 "$tests/run.py" --fixture "$FIXTURE" --mode fault run "$RUN/p3-project" "$RUN/fault"
```

Use `lint` in place of `run` to check the prepared hardware source and model elaboration. Pass `--ffmpeg "$FFMPEG"` before the subcommand or `--verilator "$VERILATOR"` after the project and output arguments to select tools outside PATH. Each replay writes `build.log`, `run.log`, `capture.h264`, and `result.json`. To score saved results against the pinned oracles and the independent FFmpeg reconstruction:

```sh
python3 "$tests/run.py" --fixture "$FIXTURE" --mode mixed score "$RUN/mixed/run.log" "$RUN/mixed/capture.h264"
python3 "$tests/run.py" --fixture "$FIXTURE" --mode fault score "$RUN/fault/run.log" "$RUN/fault/capture.h264"
```

Both scenarios use the production board-top RTL and modeled PCIe and DDR endpoints. The reported latency is modeled release to host acknowledgement. Routed timing and physical throughput are measured separately. [Matched model receipt](../../quartus/prores-avc-1080p-native-duplex/model-comparison.json)
