# D requester and reference verification

D uses the fixed transfer schedule from [the C timing experiment](../../C/latency/README.md). [lpc7d.py](../lpc7d.py) supplies the reference host implementation. The board runner uses the accelerated packer and the same envelope parser.

## Exact design and transport

[Results](results.json) record the hashes of all 26 mapped RTL files used by the requester simulation. The staged `ingress_pair.sv` hash is `b2cf2e518c95217b1b4c4a9202c660259c72a87f183812243b08a4cce303dafa`. The testbench uses the Verilator SP512K memory model from `pilot_scaler.sv`. No spatial scaler is instantiated. The simulated DMA requester, clock crossings, block ring, AV1 encoder, on-chip LAST reference and result path run together. The testbench exercises 16 active tags, fragmented and reordered completions, transmit stalls and a delayed output fence.

- Every 384-byte native 16×16 I420 record is followed by 256 bytes of `0x80`, including the last record. The rest of the fixed 3,133,440-byte input is neutral. Only native samples and neutral edge fills enter the encoder.
- The fixed 524,288-byte response begins with 61,440 zero-valued 64-bit beats. Its first offer requires a valid descriptor and a complete first record with valid padding. The 491,520-byte prefix cannot contain tile data or a prior frame's output. The monitor checks the offer, the accepted zero words and their count.
- The entropy tile, check and footer require a complete input, a drained reference writer and valid final entropy byte. The transport trailer counts the prefix in its byte length. The inherited `0x43383030` profile is checked together with the exact prefix, frame ID, requested key flag, Q index 160 and all trailing padding.
- Each packet is decoded independently by libdav1d and libaom. Both full coded pictures must agree down to the final padding sample. The checker reconstructs every 272-byte LAST record, validates chroma constancy and compares the bytes to the simulation's observed reference writes. The separate monitor compares every accepted inter read against the preceding picture's writes.

## Coverage

| Observation | [Native tests](results.json) | [Archived camera](camera-results.json) | Total |
| --- | ---: | ---: | ---: |
| Accepted pictures | 38 | 10 | 48 |
| Key / inter | 19 / 19 | 2 / 8 | 21 / 27 |
| Accepted 128-bit read beats | 437,376 | 187,136 | 624,512 |
| Accepted 128-bit write beats | 846,464 | 233,920 | 1,080,384 |
| Reference bytes verified by each decoder | 13,543,424 | 3,742,720 | 17,286,144 |

[Per-picture records](frames.csv) cover five Bando pictures per 30 Hz profile, two each at 24, 20 and 15 Hz, an eleven-picture mixed-size sequence and five setup keys for invalid requests. The mixed sequence exercises forced key refresh, switches between 360p and 480p, and key recovery following a session reset at each size. The first three 30 Hz envelopes at each size matched the corresponding C timing experiment byte for byte.

All 14 rejected commands reported `0x81`. Cold inter frames, reset inter frames, unsupported profiles, size changes without a key, reserved ID bits and corrupt first records caused no result writes. Later errors could leave 948 or 491,520 prefix bytes at rejection. The fixture verified that every partial result byte was zero and there was no completion fence. This includes a late error after a valid preceding frame. On a fault the lane may cancel a stalled reference read and may not offer a new output. The host adapter rejected 24 malformed inputs. A mutated LAST check with an updated CSV checksum was independently rejected by decoding.

The archived-camera fixture uses indices 1, 3, 4, 5 and 6 of `evidence/control/cam/input.i420`. It takes five pictures at each size, with a key at the first. The packing check independently intersperses neutral words into the native C blocks, then compares the NumPy and scalar D packers to that reference and to the actual simulator inputs. Fixture files are under `build/camera-360` and `build/camera-480` with names `0.tiled` through `4.tiled`, matching `.env` and `.env.last` files, and the complete `stream.obu`.

## Offline reproduction

Run from `fpv800` with the staged D inputs, archived native clips, host area converter and C timing fixtures in place. Rebuilding regenerates the simulator and receipts. The CPU-limited Verilator container has networking disabled and a single writable host mount at `D/verify/build`.

```bash
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
bash D/verify/build.sh
"$py" -B D/verify/camera_fixture.py
"$py" -B D/verify/check_camera.py
"$py" -B D/verify/requester_capture.py -j 2
"$py" -B D/verify/test_requester.py
```

## Physical receipt verification

Use the checker after capture. It reads recorded files and writes JSON to standard output. The command covers 34 primary trials, 32 extended trials and three live sessions.

```bash
"$py" -B D/verify/check_last.py boardD boardD-extended boardD-live{1..3} -j 2 --expect 69
```

Physical receipts expose the 128-bit rolling check for accepted on-chip writes. This is an observation of write data. Internal reads and byte-by-byte RAM traffic are visible only in simulation. The checker validates each recorded frame against both independent decoder reconstructions, checks the complete OBU and trace digests, enforces one request with no external reference bytes, and verifies frame IDs and key cadence. Use physical captures for latency and visual quality.
