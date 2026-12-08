# HawkEye board replay tests

`run_board_replay.py` exercises the static codec mailbox through Quartus STP. It stages the exact input bytes, checks the fenced frame identity and captures the requested bytes. The fixture supplies the expected output hash and total encoded size for each picture. The runner checks the capture again after STP exits.

Supply a cable and exact FPGA device name from the local Quartus JTAG session. Use the same existing lock file for every process that owns that board and cable. Apply the local clock profile and quiesce the host workload through the site's procedure before acquiring the board for replay. Run on a Linux Quartus host with Python 3.11 or later, `quartus_stp`, and `sha256sum`.

```sh
python3 run_board_replay.py "$FIXTURE_MANIFEST" "$NEW_EVIDENCE_DIRECTORY" \
  --manifest-sha256 "$FIXTURE_MANIFEST_SHA256" --bench-lock "$BOARD_LOCK" \
  --cable "$JTAG_CABLE" --device "$JTAG_DEVICE"
```

The command above validates the plan and input hashes without running Quartus. Add `--execute` to acquire the lock and replay on an already loaded image. It checks the expected persona and generation, and requires the stream epoch to stay constant throughout the replay. Use a fresh persona generation or stream epoch for a sequence-zero replay. In this mode, the operator supplies the loaded image identity.

For a volatile programming campaign, add both `--program "$CANDIDATE_SOF" "$CANDIDATE_SHA256"` and `--restore "$NATIVE_RESTORE_SOF" "$RESTORE_SHA256"`. The lock spans programming, replay and restore. The runner verifies the single JTAG silicon ID before each configuration and requires the restored native image to report 30 successful L0/x8 samples. It attempts restoration after an unsuccessful replay or attempted programming. The supplied restore image must implement the native PCIe link monitor on virtual JTAG instance zero. The report records native link restoration. A site should separately verify its host enumeration and clock state when its procedures require them.

The fixture manifest is a JSON object with `persona_id`, `generation`, optional `stream` (defaults to zero), `layout` (`av1`, `pcm1080`, or `pcm1440`), and a nonempty `frames` list in decode order. Sequence IDs start at zero. Each frame has `input` (a relative file path), `input_sha256`, `pts`, `dts`, `random_access` (integer one or zero), `encoded_bytes`, and `capture_sha256`. For JTAG PCM tests, `capture_prefix` may be set to 64 with a matching prefix hash. Omit it to capture the entire output. A prefix match establishes the recorded prefix and the fenced length.

For persona 10, set `layout` to `av1-1440p`, use stream zero, and set `keyframe` to integer zero or one for each frame. Set `output_size` to `[2560, 1440]` if included. The runner checks the four-byte-padded input against the 64 KiB ingress aperture and the exact fenced size and keyframe before fetching from `0xb40000–0xb4ffff`. This mode captures the complete output. The legacy layouts and commands retain their existing fixture forms.

## P8 upload watcher

Use the fixed, exact 1,945-byte sequence-zero fixture with persona 8, stream zero, `pcm1080`, and a 64-byte capture prefix. Prepare the matching diagnostic source with `hevc-avc-1080p-first-au-trace` or `hevc-avc-1080p-first-invalid`. Add `--p8-trace first-au --p8-watch` for the original image, or choose `--p8-trace first-invalid` for the extended invalid-return record. Both modes verify the trace schema before upload and dump the read-only diagnostic instances after the frame attempt. The watcher records the cursor and stored-write qualification bits after the first 16 writes and the final write.

`replay.log` preserves the `P8_FIRST_AU`, `P8_FIRST_AU_EXPECTED_TAG`, `P8_FIRST_AU_DUMP_PASS`, and optional `P8_FIRST_INVALID_RAW` markers. The original 96-word snapshot and extended six-word record remain compatible with the first-AU comparator. A completed diagnostic dump can accompany a failed codec replay. The runner preserves the failure and attempts the requested restore.

The first-invalid mode checks its extension schema before the first upload word. With the watcher enabled, the first sampled invalid or overwrite flag also emits the six-word first-invalid snapshot while the descriptor is still pending. This records the planned generation, epoch, and sequence even when a later upload word is rejected. Use the [pre-submit snapshot comparator](../p8-first-au/README.md#compare-a-saved-capture) on that transcript.

## Serial BAR0 replay

Compile the [BAR0 utility](../../hawkeye_bar_replay.c) and supply the configured host's `resource0` and shared device lock. Each fixture row identifies a complete output. Set `keyframe` to integer zero or one for every `pcm1440` frame. The collector verifies the live identity, sequence, length and output bytes, and records the three actual stage timings reported by the C utility.

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror ../../hawkeye_bar_replay.c -o hawkeye-bar-replay
python3 replay_bar0.py "$FIXTURE_MANIFEST" "$NEW_EVIDENCE_DIRECTORY" \
  --manifest-sha256 "$FIXTURE_MANIFEST_SHA256" --bench-lock "$PCI_DEVICE_LOCK" \
  --resource0 "$RESOURCE0" --replay-binary ./hawkeye-bar-replay --replay-sha256 "$REPLAY_SHA256" --execute
```

Omit `--execute` to verify the fixture and binary and report the plan. Set up host resource permissions and PCI memory decoding through the site's procedure. This entry point produces serial PIO smoke evidence. Use the [paced trace verifier](../../verify_paced_trace.py) with the separate pacing transport when measuring a cadence target.

## Output quality after replay

Retain the exact encoded capture and the fixture's picture order. After the timed replay and drain, select one complete copy of each distinct source GOP for scoring. Decode the same bytes through both stock decoders and compare the visible planes against the frozen reconstruction. Use the source decoded and normalized to the output geometry as the source-relative reference. For all-I_PCM routes, also require every visible sample to match the pre-encoder surface.

Attach the quality JSON to the same receipt as the timing trace. Record the image and capture hashes, the selected fixture pictures, the reference transform, both decoder versions and the elementary byte count for those pictures. Record host cadence and signaled stream timing separately. [Decoder choices and acceptance requirements](../../../../docs/hawkeye-hardware-demo-plan.md#output-quality-requirements) · [Exact comparison and metric commands](../README.md#decoded-output-quality)

## Offline tests

```sh
python3 -B test_board_replay.py
```

The test replaces Quartus commands and emulates virtual JTAG scans, descriptor acceptance, output leases and the native link monitor with Tcl. It exercises dry-run, exact captures, fenced errors, stale completion tags, bad bytes, wrong silicon, missing tool success markers and restore failure. On a checkout with the first-AU fixture, it also checks all P8 watcher and dump markers. Pass the path to the exact `first-au.hevc` as the optional test argument to use an external copy. Separate mock BAR0 cases exercise expected identity, exact AV1 and 1440p PCM captures, and capture corruption rejection. With `cc` and Tcl installed, the same test compares the actual persona 10 C and Tcl descriptor words and exercises exact-fit and oversize transfers.
