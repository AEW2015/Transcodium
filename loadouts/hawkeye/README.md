# HawkEye host replay

[Source inventory](transcoder/README.md) · [Build and test entry points](tests/README.md) · [FPGA utilization](../../benchmarks/hawkeye/utilization.md)

The BAR0 utility runs on a little-endian Linux host with the matching HawkEye codec image and an assigned PCI memory BAR. It uploads one compressed picture, submits its descriptor, checks the fenced completion, saves the encoded picture, and releases the output slot. It prints elapsed times for upload and staging, codec service, and fetch and release. [Hardware evidence](../../benchmarks/hawkeye/README.md)

The source snapshot and preparation script for the standalone ProRes → HEVC hardware diagnostic are in the Quartus loadout. [Quartus project](quartus/README.md)

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror -o hawkeye-bar-replay hawkeye_bar_replay.c
./hawkeye-bar-replay "$RESOURCE0" info
./hawkeye-bar-replay "$RESOURCE0" frame 0 0 0 0 1 "$INPUT" "$CAPTURE"
```

`RESOURCE0` is the sysfs resource file for the selected board. Use a new `CAPTURE` path. Provide the stream, sequence, PTS, DTS, and random-access flag from the approved fixture for each picture. Record the running persona and generation and compare every capture with the fixture’s encoded hash. Preserve the input order when replaying an inter-picture GOP.

The explicit 1440p PCM mode checks the expected persona, output size and keyframe flag. Use stream 0 and the base image identified in the fixture receipt. [Output modes and fixture requirements](../../docs/hawkeye-hardware-demo-plan.md)

```sh
./hawkeye-bar-replay "$RESOURCE0" frame-pcm1440 0 "$SEQUENCE" "$PTS" "$DTS" \
  "$RANDOM_ACCESS" "$INPUT" "$CAPTURE" "$PERSONA" "$EXPECTED_BYTES" "$KEYFRAME"
```

The `layout`, `layout-pcm` and `layout-pcm1440` commands dump descriptor examples without opening a device.

## Paced trace verification

Run the verifier against measured host records and the fixture manifest. The caller supplies the pace, declared playout budget and configured queue capacity.

```sh
python3 verify_paced_trace.py "$TRACE_JSONL" "$FIXTURE_MANIFEST" \
  --fps 32 --seconds 600 --playout-ms "$PLAYOUT_MS" \
  --queue-capacity "$QUEUE_CAPACITY"
```

The JSONL header supplies `scheduled_fps`, `output_size`, `persona_id`, `release_clock`, `start_ns`, `drained_ns`, `outstanding_at_drain`, `transport`, and `routed_timing_pass`. Each subsequent line records one picture’s `sequence`, `fixture_index`, `pts`, `dts`, `input_sha256`, `input_bytes`, `output_sha256`, `output_bytes`, `scheduled_release_ns`, `uploaded_ns`, `submitted_ns`, `fenced_ns`, and `host_complete_ns`. Timestamps for the host stages share `CLOCK_MONOTONIC`. PTS and DTS use time base `1/fps` for this replay.

The score records distinct input and output access units, peak due backlog within each minute, and unfinished pictures at each full minute boundary. Use the backlog observations and the verified final drain to check for accumulation during the run. Check distinct decoded pictures with the independent decoder.

The verifier checks output identity, picture order and host timing. It reports cadence, deadline misses, backlogs per minute, stage latencies and transferred bytes. A qualifying receipt requires evidence that the traced run used PCIe DMA and the fitted image passed routed timing. Keep the board transcript and fit receipt with the trace. [Hardware acceptance criteria](../../docs/hawkeye-hardware-demo-plan.md#pass-criteria-and-demo-evidence)

## Partial image verification

Use Python 3.11 or newer to check the base and persona manifests. The verifier checks the intended Arria 10 device, interface version, full-image and static QDB hashes, and exact partial-image bytes. It also checks the manifest’s fit and timing report digests. Review the reports for timing sign-off before programming a physical board.

```sh
python3 pr_manifest.py verify "$BASE_MANIFEST" "$PERSONA_MANIFEST"
```

The `base` and `persona` subcommands generate these manifests beside their artifacts. For a supported image pair on the reserved bench, drain outstanding work and release the old output lease before using the verified BAR loader. It passes the checked partial image to the C helper through a sealed Linux file descriptor. The helper checks the post-load persona and generation before starting the next fixture. [Offline switch and rollback receipt](../../benchmarks/hawkeye/pr-aba-rtl.json)

```sh
python3 load_pr_over_bar.py ./hawkeye-bar-replay "$RESOURCE0" "$BASE_MANIFEST" "$PERSONA_MANIFEST"
```
