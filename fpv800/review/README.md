# Independent implementation and measurement checks

All scripts in this directory read existing files. They neither rebuild the design nor access the board.

## Mapped resources

The two complete LFCPNX-100 LFG672 speed-grade 9 implementations include the PCIe bridge, DMA and codec. Both use 1 of 4 PLLs and the single PCIELL. The placement log reports occupied SLICE sites after packing independently of logical LUT capacity.

| Profile | LUT4 / 79,872 | SLICE FF / 79,872 | Packed sites / 39,936 | EBR / 208 | LRAM / 7 | 18×18 equivalent / 156 | ACC54 / 78 |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 21,916 | 15,011 | 23,801 (59.60%) | 23 | 1 | 76.5 | 16 |
| B unified | 25,435 | 17,385 | 27,375 (68.55%) | 29 | 1 | 76.5 | 16 |

The logical multiplier count in the map report corresponds to 153 of 312 MULT9 units. The earlier two-profile B experiment in `map-B1.json` is superseded by `map-B2.json`. Read `map-A.json`, `map-B2.json` and `structure.json` for inventory and hashes. Packed site counts are from the corresponding `par.log` files.

The map inspection found no new clock edges in the changed codec modules and neither spatial scaler in the selected sources. The HDL still instantiates an unused split-mode writer costing 1,573 LUT4s and 41 registers in the hierarchy report. Removing this idle hardware is a possible follow-up optimization that requires a new implementation run.

## Clock domains

The board and PLL derive 250 MHz DMA and 83⅓ MHz codec clocks from 125 MHz. The reviewed PDC sets 50 ps uncertainty and datapath-only limits of 3.85 ns DMA to codec and 11.85 ns codec to DMA. Both candidate shells retain the R16Z-S5 descriptor and pixel FIFOs into the codec, the results FIFO back to DMA, and the error synchronizer. LPC7 split and pilot requests are blocked. The codec accepts a complete native image, with neutral border padding, through one or more LPC7 transactions.

| FIFO | Direction | Nominal payload | Address bits | Mapped RAM |
|---|---|---:|---:|---|
| Descriptor | DMA → codec | 128 bits, 66 used | 2 | 102 LUTRAMs |
| Pixels | DMA → codec | 33 bits | 10 | 2 EBRs |
| Results | codec → DMA | 65 bits | 5 | 204 LUTRAMs |

Registered Gray pointers and two receiving stages control each FIFO. The pixel FIFO reserves an address before publishing its pointer on the RAM write edge. The reset logic uses local release chains and mutual ready observation. Use the existing reset before each new replay and keep the same file descriptor and frame ID throughout a B picture. A reset between segments destroys context. After an error, reinitialize with a key picture before reusing LAST.

Radiant reports 124 ignored `async_reg` attributes for each mapped design. Of those, 106 names cover the active FIFOs and error stages. The source also contains `syn_preserve`. An expanded timing report allows a direct inventory of the named timing endpoints. The expected setup lists contain 101 control pins including Gray first stages, receiving stages, handshake release and error logic. Local hold lists cover 54 control pins. First crossing stages have datapath-only limits. The data inventory excludes constant first-stage release inputs. Additional LSR pin checks cover 14 reset and release terminals for setup and six local DMA terminals for hold. `endpoints.py` separately compares the specified distributed-RAM, pixel EBR and sink-data pins against the historical R16Z-S5 ledger.

The timing audit compares three corners with the resident R7S8 operating conditions, constraint sets and unconstrained ports and endpoints. It checks the same ten physical terminals flagged on R16Z-S5 for PCIe link status, reset and the indicator. R16Z-S5 reports nine rows because it groups the two reset250 LSR terminals, while A and B report ten. The merged reset and separate rows have the same reset source and destination pins. The generator can report the link LED’s C input net as `application.transaction_up` or `application.endpoint.transaction_up`. The normalization accepts only this exact pin and net pair. In the verified shell, `bridge_top.sv` lines 21–27 and 187–188 drive both reset flops together and connect `link0_tl_link_up_o` directly to `transaction_up`. The A and B mapped netlists confirm these terminations. The audit retains the original uncovered row count and raw coverage. `check_aliases.py` runs 14 negative controls including a duplicated reset pin, a changed source, a different link input, and a row count mismatch. Rounding the covered connection count to a percentage varies with circuit size. The script requires zero failed timing endpoints, zero total negative slack, no negative listed endpoint slack, no dropped constraints in PAR and no unrouted connections. The complete check also validates DRC and bit generation logs.

A passing receipt covers only these checks. Static timing and pin enumeration cannot establish metastability MTBF, per-arc settling or complete asynchronous protocol correctness. The historical 85-pin pilot path binding and 5.484 ns pilot settlement margin were specific to the R16Z-S5 route and cannot qualify these implementations. A 30-endpoint timing report only supports the aggregate timing review.

## Routed results

Each corner lists the worst reported endpoint slack in ns. Setup uses the speed-grade 9 high-performance 1.0 V model. Hold uses the minimum-delay model. The reports cover all tested resolutions through profile selection in a single bitstream per architecture.

| Design and seed | Setup 100 °C | Setup −40 °C | Hold −40 °C | Covered connections | Disposition |
|---|---:|---:|---:|---:|---|
| A5 | +0.056 | +0.117 | +0.017 | 104,679 / 104,689 | DRC and bit generation passed |
| A8 | −0.080 | +0.035 | +0.026 | 104,679 / 104,689 | Rejected at setup, 4 hot endpoints |
| B5 | +0.240 | +0.201 | +0.026 | 121,562 / 121,572 | DRC and bit generation passed |
| B8 | −0.372 | −0.133 | +0.011 | 121,562 / 121,572 | Rejected at setup, 1 endpoint in each corner |

The seed 8 A failure includes a control-register input in the DMA domain. The seed 8 B failure terminates at the asynchronous local reset input of `encoder_reset[1]`. The seed 5 B design meets those reset timing checks. These are routed STA results. PAR estimates alone would have rejected A5. The original client logs were truncated during placement. The team recovered PAR summaries from the original runs and compared the mapped UDB hashes.

Each `route-*.json` stores the stage, original route directory, file hashes and corner results including the worst named pin. The separate `endpoints-*.json` reports control, reset and payload inventories. Both accepted seeds have all expected active control and reset pins and the archived payload pin counts. Their smallest listed slacks over these groups are +0.861/+1.025/+0.056 ns for A and +1.150/+1.213/+0.032 ns for B in table order.

| Image | SHA-256 |
|---|---|
| A5 | `4092907f66cec08acc7a729691b0f846567c713d73a2adf5bda21e36a6a8a7ea` |
| B5 | `307d3d4e46f088968b40bdcfcc434f0ae596660a09308826571340e376983100` |

## Transport and simulation

`bounds.csv` separates raw I420 demand, LPC7 transport and the reference traffic inside that transport. B uses host RAM across the existing PCIe port. The physical LAST return record for larger pictures is 264 bytes per 16×16 block. The core record and the host-to-card reference field retain 272 bytes. On a key picture B's input reference field is filled and ignored. A stores no off-chip reference. Both designs transfer their native inputs from the host and return packet data.

Each LPC7 transaction transports 3,133,440 input and 524,288 output bytes before bus overhead. The DMA input pipeline accepts at most one new 32-bit word every four 250 MHz clocks. Ingress alone consumes approximately 12.534 ms per transaction. B requires one transaction through 480p, two for 540p or 720p, and five for 1080p. At 1080p this limits ingress to about 15.96 pictures per second before any additional costs. The tabulated MB/s values are offered load at each specified rate.

`dma.csv` summarizes 24 coded pictures from the agents' existing requester simulations with stalls, read reordering and both clocks. A used synthetic fixtures and B used the first three Bando pictures per profile. A's nine native packets matched its codec-only test. B's fifteen packets differed from the ideal handshake codec-only run despite identical inputs, with size differences from −5 to +2 bytes. Entropy feedback relative to block issue changes with backpressure. Both decoders matched the full reconstructed B references saved by the requester checker. Score the board's own bytes independently. These simulated transaction times exclude host, wireless link and display costs.

`protocol.py` verifies completed replay receipts using integer thirds of a nanosecond. It reconstructs an 800 kb/s serial link, restricts presentation to frames captured by the current source tick, and checks the 33⅓, 50 and 66⅔ ms budgets. It checks stream and CSV digests, temporal delimiters, frame IDs, bitrate, one-second windows, frame counts, immutable input hashes across matching replays, quality means and vision denominators. It reports missing scores separately. Cross-group payload differences are recorded. This checker does not independently decode frames or run network inference. For live captures the checker uses actual dequeue, ioctl and completion timestamps, derives skipped frames from camera IDs and separates camera gaps.

## Reproduction

Run from this directory on the evaluation machine. `control.py` verifies historical report digests, exercises three negative tests and regenerates `control.json`. Set `FPV_QUAD` to relocate the sibling quad archive. The remaining checks use local files and `control.json` directly.

```sh
python3 -B control.py
python3 -B audit.py --map ../A/build/map
python3 -B audit.py --map ../B/build/map2
python3 -B analyze_map.py ../A/build/map ../B/build/map ../B/build/map2
python3 -B bounds.py
python3 -B dma.py
python3 -B protocol.py sim alt extended q120 q240
# After camera and hardware capture followed by scoring
python3 -B protocol.py board board-live board-extended
```

Select the corresponding seed output after its Radiant run. The timing-only check works before DRC. The full route check requires a complete bitstream and the expanded inventory requires a long-form timing report.

```sh
python3 -B audit.py ../A/build/route --map ../A/build/map --before-drc
python3 -B audit.py ../A/build/route --map ../A/build/map
python3 -B endpoints.py ../A/build/route/routed.twr
python3 -B audit.py ../B/build/route2 --map ../B/build/map2
python3 -B endpoints.py ../B/build/route2/routed.twr
python3 -B check_aliases.py
python3 -B summarize.py
```

Run `protocol_test.py` with the camera Python environment for an isolated regression of the live scoring path. It uses the saved segmented B simulation output, a stub camera and temporary records to exercise one source gap, two skipped captures, initial blank handling, both decoders and rejection of a deliberately invalid future frame. The fixture is excluded from all benchmark results.

`cli_test.py` checks the shell syntax and argument forwarding of `session.sh`. It then calls `board_run.main` with a stub device, a temporary home directory, a fake driver and the real packing, fast-submit, packet extraction and decoder routines. It supplies 10 simulated A envelopes and 33 simulated B envelopes through the mock ioctl at the five native sizes. The test shortens file input to two synthetic pictures per A profile and three Bando pictures per B profile. It checks all six additional low-cadence CLI dispatches for each architecture. It excludes device activation, reprogramming, the actual driver and any performance measurement.

## B decoded reference verification

Run after board capture. The checker needs the camera environment's NumPy and FFmpeg and does not require the original input videos.

```sh
cd ..
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
"$py" -B review/last.py board board-live board-extended --expect 224 -j 3 > review/board-last.json
```

The count of 224 assumes 187 B file replays with alternate rates, 5 live runs and 32 longer replays. For a subset pass a group, profile or scene directory and its own `--expect` count. Each B capture needs `encode.json`, `stream.csv` with per-picture `last_sha256`, and `stream.obu`. Both libdav1d and libaom decode the full coded size by default. Select `--decoder libdav1d` or `--decoder libaom-av1` to run one.

`last.py` verifies the CSV and OBU hashes, frame sequence, byte counts, segment counts and key cadence. It streams full decoded I420, retaining every coded sample in the right and bottom padding. It visits superblocks in raster order, visits their 16×16 blocks in Morton order and packs each luma column into the returned byte order. Every sample in each 8×8 U and V block must equal its first sample. The resulting two chroma levels and fourteen zero padding bytes finish each 272-byte record. The checker compares the digest of this reconstruction to the host-returned LAST hash on every picture. It verifies that both decoders produced identical raw frames. This tests the completed output reference. It does not inspect internal predictor state or the receiver's tolerance to packet loss.

The isolated CLI regression checks the thirty-hertz path at all five sizes using 15 B requester pictures, 13,800,192 returned reference bytes and both uncropped decoders. It rejects an altered frame digest with a valid CSV checksum, and a single altered chroma sample on a padded line. The two 90-frame CLI cases per architecture test dispatch and input hashes only. The camera fixture also verifies its three B references.

## Delivery figure

Use the system Python from `fpv800` to run `python3 -B review/budget.py --source board` once `reports/profiles.json` contains all ten board profiles at 30 fps. The script emits `reports/latency.png` and `reports/latency.svg`. Omitting `--source` uses the board if complete or the explicitly labelled core RTL results. The figure pools percentiles across the sixteen one-second clips. The measured packet-ready duration and modeled link delivery percentile are distinct. The numeric columns include any values above the graph's range, marked by arrows.
