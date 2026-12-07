# Fixed HEVC to AV1 1080p BAR0 pace diagnostic

The source package contains the approved 24-picture, eight-GOP fixture
and a fixed stream-0 profile for 3 or 600 seconds at 32 Hz. It expects
the planned 16-credit flat image whose preparation receipt is pinned in
`source-pins.json`. Confirm the exact image with the successful short
hardware campaign and its programming receipt before using this tool.
The BAR mailbox checks generation 1 and persona 2. Its base-ID CSR is
write-only, so the result records the expected image as external provenance.

Verify the supplied archive checksum and build the helper under the
ordinary user in a clean extraction.

```sh
/usr/bin/python3 -IB prepare_host.py SOURCE_PINS_SHA256
```

An authorized operator can place the prepared files at
`/root/hawkeye-hevc-pio32` under the normal guarded BAR permissions.
The package performs no installation or sudo policy changes.

```sh
/usr/bin/python3 -IB /root/hawkeye-hevc-pio32/paced_bar0.py --seconds 3 >capture-3s.tar
/usr/bin/python3 -IB /root/hawkeye-hevc-pio32/paced_bar0.py --seconds 600 >capture-600s.tar
```

The harness locks the same BAR0 resource as the existing smoke test,
verifies PCIe state, enables memory decoding only for the run, and
restores the preflight state on exit. It issues serial stream-0
transactions through the mailbox PIO and verifies every output packet
before the following picture. Deadline misses do not skip scheduled
pictures. All 24 fixtures repeat, with the next GOP starting at its
approved random-access picture. The descriptor uses the sequence as
PTS and DTS at a 1/32 time base, while access and keyframe flags come
from the archived fixture.

The capture directory is announced on stderr as `HAWKEYE_PACED_BAR0_DIRECTORY`.
The final `capture.obu` and `trace.jsonl` appear after exact frame checks,
a hardware mailbox drain readback, and restored PCI state. On success,
stdout carries an archive with those two files. A failed
run keeps its partial files and withholds the successful trace. The
trace clock is Linux `CLOCK_MONOTONIC` in both processes. The timestamps
include the absolute release, first and final upload, submit request
and acknowledged command, first fenced completion observation, fetch
start and finish, and output lease release acknowledgement. The
serialized diagnostic includes process launch, host scheduling and
per-frame verification effects.

Use the unchanged scorer from the package directory.

```sh
/usr/bin/python3 -B verify_paced_trace.py CAPTURE_DIR/trace.jsonl \
  fixture/manifest.json --fps 32 --seconds 3 --playout-ms 50 --queue-capacity 1
```

Use `--seconds 600` for the full run. The 50 ms playout and one-picture
queue parameters match the existing serial diagnostic convention.
A valid PIO run produces a JSON cadence and latency report with
`qualified: false` and exit status 1. The verifier reserves qualification
for a passing routed DMA run. The harness emits `transport: pcie-pio`.
