# Independent C reference and requester checks

C stores the reconstructed AV1 LAST picture on chip. These tools exercise one full LPC7 request per picture. They use native 640×360 or 854×480 I420. The tests, including the CLI fixture, run without a physical device. The board checker reads existing receipt files.

## Requester simulation

[Results](results.json) and [per-picture observations](frames.csv) identify the tests and their input, simulator and source hashes. The Verilator model includes the staged DMA requester, clock crossings, codec, LAST memories and result writer. It excludes the hard PCIe PHY, real host timing and analog clock behavior. The 26 submitted RTL files in the simulator were checked against the map inputs. The only elaborated module from `pilot_scaler.sv` is its Verilator-only SP512K memory model. The spatial scaler is absent from the mapped design.

| Check | Result |
| --- | ---: |
| Accepted pictures including setup keys for negative cases | 111 |
| Key and inter pictures | 17 and 94 |
| LAST reads checked against prior writes, in 128-bit beats | 2,184,704 |
| LAST writes checked against both AV1 decoders, in 128-bit beats | 2,547,008 |
| Exact bytes checked in each decoder | 40,752,128 |
| Stalled LAST read cycles with stable data | 20,266,731 |
| Stalled requester transmit cycles | 5,825,580 |
| Rejected invalid requests with no DMA result writes | 7 |
| Rejected malformed host adapter cases | 21 |

The 30 Hz cases each cover 35 successive Bando pictures with a key refresh after 30 pictures. The 24, 20 and 15 Hz cases each use five pictures at both sizes. A nine-picture sequence exercises key refresh, geometry changes and BAR session reset followed by a key. Two additional keys establish valid state for later invalid requests. The requester rejects an initial inter frame, inter after reset, inter after a geometry change, an invalid upper ID bit, an unsupported size, and bad first or last transport padding. All seven reported BAR status `0x81`.

The harness uses a 3-to-1 DMA-to-codec clock ratio, 16 outstanding tags, reordered and fragmented read completions, transmit stalls and a delayed completion of the output fence. The observer checks held reads, accepted reads and writes, and consumption before overwrite. Columns `cycles` and `tx_stalls` count simulated DMA ticks, while `rd_holds` counts codec ticks. These counts depend on the synthetic traffic pattern. Use physical receipts for performance estimates.

Each independent decoder consumes the raw OBU stream at coded size. The coded surfaces are 640×384 and 896×512. [Repack](../../review/last.py) recreates raster superblock order, Morton block order, luma columns, constant chroma levels and zero record padding. Every 8×8 chroma block is checked for constancy. During simulation, every byte of the resulting 272-byte records must agree with the passive write trace. Both uncropped decoder outputs also have to agree. The check field is verified independently with the scalar recurrence and the compiled implementation.

[Packet comparisons](packet-schedules.csv) use the same native input hashes across three schedules. Of 100 C requester packets, 92 matched the ideal-handshake B core exactly. The same 100 C simulation packets differed from B's archived board run, with length changes of −4 to +9 bytes per picture. None of the 70 simulated 30 Hz packets matched the repeat B hardware run. Backpressure changes when entropy feedback reaches the next block. Compare physical captures directly for quality and rate.

## LPC7 interface

Use [lpc7c.py](../lpc7c.py) with the existing unsplit LPC7 request. There is no host reference buffer.

- `frame_id(index, w, h, fps=30, key=True)` puts the index in bits 55 through 0. Bits 58 through 56 select 360p or 480p. Bits 60 through 59 index the rates 30, 24, 20 and 15. Bit 61 requests a key. Bits 63 and 62 must be clear. The board runner stores the source number above the low 24 picture-index bits.
- `pack(raw, w, h)` accepts one visible native I420 picture, fills incomplete superblocks with neutral samples and pads to 3,133,440 bytes. The host sets the key flag at startup, each scheduled refresh and after a reset or size change. A failed request requires a session reset and key.
- `parse_checked(envelope, fid)` checks the 524,288-byte LPC7 envelope and returns an AV1 packet and a 32-character lowercase check value. `parse(envelope, fid)` returns only the packet. The tile is padded with zeros to eight-byte alignment, followed by 16 check bytes and a 16-byte footer. The footer carries the exact ID, tile length, key flag, Q index 160 and profile `0x43383030`. The final transport trailer uses magic `0x37525043`.
- The check starts at zero per picture. For each accepted 128-bit little-endian write, shift the accumulator left one bit, retain 128 bits, XOR with `0x87` if its former top bit was set and XOR with the write word. Interpret the returned 16 bytes as a little-endian integer for `last_check128`. The hardware check observes the ordered write data. It does not directly read RAM and cannot prove all read-path behavior. The full passive read/write observations are available in simulation.

## Reproduction

Run from `fpv800` with the C staged tree, map inputs and native study files in place. The build runs the installed Verilator container without networking. Its only writable host mount is `C/verify/build`. The Python interpreter below supplies NumPy and the two-decoder FFmpeg build.

```bash
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
bash C/verify/build.sh
"$py" -B C/verify/requester_capture.py -j 4
"$py" -B C/verify/test_requester.py
"$py" -B C/verify/compare_packets.py
"$py" -B C/verify/camera_fixture.py
"$py" -B C/verify/test_cli.py
```

The [CLI regression](cli-results.json) checks the session script syntax and argument order, calls the Python preflight against all 207 planned trials, and verifies dispatch of the full schedule with a mock driver and camera. It exercises 19 shortened trials through the real packing, ioctl buffer, response parsing, logging and dual-decoder code. It reuses 275 simulated responses across the branches, including a camera gap, two skipped samples and both host area converters. The camera fixture uses ten additional simulated pictures generated from archived input. Synthetic timing and shortened trials stay outside the measurement tree.

## Read-only physical receipt verification

Run the following after capture. The first command covers 136 primary and alternate-rate clips, six live sessions, 32 extended replays and one endurance run. The second includes the additional 32 full-length trials and writes the combined JSON expected by `C/bench/analyze.py`. The checker also accepts a direct path to a profile or a single scene.

```bash
"$py" -B C/verify/check_last.py boardC boardC-live{1..6} boardC-extended boardC-endurance -j 3 --expect 175
"$py" -B C/verify/check_last.py boardC boardC-live{1..6} boardC-extended boardC-endurance boardC-full -j 3 --expect 207 > C/results/last.json
```

The default runs both libdav1d and libaom. Each trace and OBU digest, picture ID, packet boundary, request count, key schedule and check field must agree. Missing groups, duplicates, wrong counts, extra decoded data and check disagreements produce a nonzero exit. JSON goes to standard output. `last_bytes` describes the reconstructed aligned reference volume. External LAST transfer bytes must be zero. Without the compiled helper the same computation runs through the slower scalar Python path. The mutated-check regression rewrites the fixture's trace hash and confirms that the independent decode still rejects the wrong check.
