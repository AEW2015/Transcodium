# Transcodium at 800 kb/s on CertusPro-NX

Open the [executed notebook](results/FPV800-memory.executed.ipynb) or the [offline report](results/report.html) for results. The [scene manifest](results/input-manifest.csv) identifies every new scored run by native input, stream, trace, source, and image or simulator digest. The [build manifest](results/image-manifest.csv) binds the tested designs to source and timing reports. Only physical sessions have volatile-load and rollback receipts.

## Physical builds

The two 480p entries use the same search grid, Q160, one LAST picture, 30 fps and gain code 9. The suffix /90 allows at most 90 committed pictures between keys. The causal scene detector can request an earlier key. Feedback can force one after loss. Both 540p builds use zero displacement. The numeric codes describe runtime settings on the indicated image.

| Profile | Picture memory | Volatile image | Source manifest | Host submission |
|---|---|---|---|---|
| F9/90 at 854 × 480 | On-chip | [F route 1](../F/build/route1/routed.bit) | [F inputs](../F/build/map/inputs.sha256) | [F runner](../F/build/cadence_capture.py) |
| H9/90 at 854 × 480 | LPDDR4 | [H route 63](../H/build/route63/routed.bit) | [H inputs](../H/build/map6/inputs.sha256) | [H runner](../H/build/cadence_capture.py) |
| J90 at 960 × 540 | On-chip | [J route 1](../J/build/route1/routed.bit) | [J inputs](../J/build/map/inputs.sha256) | [J runner](../J/build/cadence_capture.py) |
| K90 at 960 × 540 | LPDDR4 | [K route 63](../K/build/route63/routed.bit) | [K inputs](../K/build/map6/inputs.sha256) | [K runner](../K/build/cadence_capture.py) |

These are board-specific experimental FPGA images. The physical setup uses the LFCPNX-100-9LFG672I PCIe bridge, the matching LPC7 driver, a native I420 source and host-generated AV1 framing. The paired and cadence session wrappers perform the controlled volatile load, driver checks, input checks, capture and rollback. Standalone capture scripts expect that session context. A direct load by itself does not provide a video display. The [receipts](results/sessions.csv) and [routing table](results/implementation.csv) identify the exact builds. The [paired AV1 archive](results/flight-AV1.zip) contains original packets and traces from both flight scenes.

The [block explorer](results/motion.html) works offline and displays the decoded modes and motion vectors for every visible block on the first 30 pictures of each benchmark. The [motion evidence](bench/mv/results/summary.csv) uses libaom on the measured AV1 payloads. Counts exclude blocks completely outside the active crop. A skipped residual and a nonzero vector may occur together.

## Architecture keys

| Label | Picture store | Inter prediction | Native input |
|---|---|---|---|
| A | None | Historical all-key encoder | 360, 480, 540, 720 and 1080p |
| C, D | Internal EBR and LRAM | LAST at the same position | 360 and 480p |
| E | Internal EBR and LRAM | LAST with AV1 skip | 360 and 480p |
| F | Internal EBR and LRAM with a protected stripe | LAST with nine positions, predicted motion vectors and AV1 skip | 360 and 480p |
| J | Revised internal banking | E codec | Through 540p |
| G | On-board LPDDR4 | E codec | 360 and 480p |
| H | On-board LPDDR4 with a protected stripe | F codec | 360 and 480p |
| K | On-board LPDDR4 | E codec | All five native sizes |

B was a historical PCIe and host memory experiment. It is excluded from the reference paths and recommendation. Some fixtures check hashes against the historical input preparation metadata. That check never imports prior reference pixels or decisions. The host supplies one native I420 picture at a time, padded in 64-pixel tiles for the requester. Camera resize happens on the host. Coding, motion search, syntax and reconstruction run in RTL.

The standard stream uses an initial key and 29 predictive pictures per 30 Hz group. The host can also request a key on recovery. The dedicated cut experiment and all 90-picture full-file runs enable a causal content detector. The 60- and 90-picture short tests disable it. F9 means gain code 9 at 480p, the strongest one-second piloting result of the motion sweep. F9/90 keeps that setting and enables the longer adaptive interval. The complete files also contain the screening windows, so these comparisons are descriptive.

Visual examples use the actual encoded packets. The link model serializes whole packets at 10 µs per byte, carries backlog forward, and holds the most recently available picture at each deadline. It excludes MAC overhead, sensor exposure, display and receiver decode. Absolute scores must be read in the context of the full-HD presentation reference and the deliberately restricted transform, prediction and chroma modes. A missing architecture or size in a physical table indicates a test with no qualifying capture.

## Reproduce the offline tables

Run from the repository's fpv800 directory on the bench workstation. Scoring uses the camera environment, its adjacent FFmpeg, the archived uncompressed suite and the local task models. Chart rendering uses the system Python. The kernel is registered as scu200-camera. Existing work and evidence directories are reused. None of these commands opens the physical board.

```bash
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B E/bench/full_check.py KJFH
"$PY" -B E/bench/recovery.py E
"$PY" -B E/bench/recovery.py F
"$PY" -B E/bench/recovery.py H
"$PY" -B E/bench/scan.py -j 2 E480 C480 C360 J540 F480 E90r-480 J90r-540 F9-480 F90-480 H480 H9-480 H90-480 K480 K540 K90-480 K90-540
"$PY" -B E/bench/regions/analyze.py K H > E/results/regions.json
python3 -B E/bench/samples.py
bash E/bench/secondary.sh 2
bash E/bench/harvest.sh --book
```

The hardware sources are in evidence/boardE* and the other board-prefixed directories. For a new physical group, use E/bench/score_runs.py with group names, then E/bench/protocol.py and the design's verify/check_last.py. The latter accepts evidence directory paths and an expected run count. Keep one group per input configuration. Scores cache only complete trials. Recompute an experiment in a new group when changing its inputs. The [receiver test](bench/recovery.py) drops entire packets and checks both overscan and active pixels after a clean random-access restart. The [multi-window test](bench/scan.py) covers ten non-overlapping eleven-frame blocks per full recording.

Use E/bench/playback.py onchip camera sizes motion cadence to rebuild the internal viewing copies. Additional single-letter arguments H or K require the corresponding physical captures. Run E/bench/preview.sh after the full videos are rendered to embed short clips in the notebook. Never rescore the H.264 copies. Assess active pixels from the original AV1 OBUs.

The following commands reproduce verification for the two LPDDR4 designs in the existing bench checkout. The native VMAF and SSIM pass covers each one-second screen. The deadline tables use a shared 1080p timeline. Scoring a complete file also checks decoded pixels, and the separate LAST check includes coded padding.

```bash
hg=(boardH boardH-extended boardH-cut boardH-repair boardH-live{1,2,3} boardH-full)
kg=(boardK boardK-full boardK-live{1,2,3,4,5})
hx=(boardH-tuned-full boardH-refresh-full boardH-live90)
kx=(boardK-refresh-full)
all=("${hg[@]}" "${kg[@]}" "${hx[@]}" "${kx[@]}")
"$PY" -B E/bench/score_runs.py -j 2 --large 5 "${all[@]}"
python3 -B E/bench/protocol.py "${all[@]}" > E/results/protocol-lpddr.json
"$PY" -B E/bench/native_metrics.py boardK boardH
"$PY" -B H/verify/check_last.py --expect 102 -j 2 "${hg[@]}" > H/results/last.json
"$PY" -B K/verify/check_last.py --expect 122 -j 2 "${kg[@]}" > K/results/last.json
"$PY" -B E/bench/verify_lpddr.py --route H/build/route63 --expect 33 "${hx[@]}" > H/results/last-more.json
"$PY" -B E/bench/verify_lpddr.py --route K/build/route63 --expect 32 "${kx[@]}" > K/results/last-more.json
"$PY" -B E/bench/playback.py H K stores cameras final
bash E/bench/preview.sh
```

The [LPDDR4 block extractor](bench/mv/lpddr.py) reads each paired OBU and compares libaom motion and skip fields at the same visible coordinates. It writes only to new directories. To reproduce the [original tables](bench/mv/results/lpddr/summary.csv) separately, invoke `"$PY" -B E/bench/mv/lpddr.py --name lpddr-repeat --expect 289 evidence/board{H,K}*`. See [DDR checks](bench/regions/README.md) for what the two logical picture regions can establish. The original results are specific to the measured footage and hardware revision.

The new cadence runners are staged separately from the original hardware captures. The following offline commands create and test these host applications. The test harnesses validate the submission bytes against archived DMA fixtures. Their clocks and stale-frame simulations are excluded from the measurements.

```bash
python3 -B E/bench/cadence.py
python3 -B E/bench/cadence540.py
python3 -B E/bench/tuned480.py
for a in E J F; do "$PY" -B "$a/build/cadence_test.py"; done
for a in E J; do "$PY" -B "$a/build/retest_test.py"; done
python3 -B E/bench/snapshot_timing.py
for a in K H; do "$PY" -B "$a/build/paired_test.py"; done
```

The streaming scorer checks both decoders for every picture and holds only the task window. To reproduce its equivalence tests, run E/bench/stream_score.py and then repeat with --test-holds using the notebook Python. The first checks the entire 900-frame score and trace against the original on-disk version. The second includes blank, repeated and skipped ticks. Short clips retain their existing scorer.

The full-file reference for each resolution is verified before programming. The 540p scene detector checks an 8-pixel grid in luma with matching chroma samples on the host. A shift must be both large and widespread relative to recent motion. The sender immediately accepts an explicit recovery request. The bench does not implement a feedback radio. Recorded [phase averages](results/phase.csv) use matching frame positions within each source second and equal clip weights. The more frequent keys are not used to realign a longer-interval stream.

## Simulation evidence

```bash
bash E/bench/simulate_sizes.sh E -j 2 --height 480 360
bash E/bench/simulate_sizes.sh F -j 2 --height 480 360
bash E/bench/simulate_sizes.sh F -j 2 --height 480 --modes 1 9 131 255
bash E/bench/simulate_sizes.sh H -j 2 --height 480 --modes 9
bash E/bench/simulate_sizes.sh G -j 2 --height 480 360
bash E/bench/simulate_sizes.sh H -j 2 --height 480 360
bash E/bench/simulate_sizes.sh J -j 2 --height 540
bash E/bench/simulate_sizes.sh K -j 2 --height 480 360 540 720 1080
```

These commands use the pinned Verilator binaries on the bench. The [LPDDR4 tests](ddr/README.md) include burst scoreboards, injected faults and a shared-clock AXI responder. The full requester model has deterministic PCIe stalls. It supplies no analog training or radio model. Keep the early 150 MHz exploratory G result separate from rtlG-shared. Frame and reference identity for the revised status path is established by E/physical/release/check.py with --dma and the original camera fixtures. A separate [BAR test](physical/dma/README.md) exercises actual completers and backpressure. The final monitor samples passive pre-edge status against the previous registered address. Explicit read expectations remain post-edge.

## Physical build and signoff

Start with the immutable implementation snapshots and manifests. Avoid overwriting an evidence tree or a reviewed bitstream. The E and F boards use their local board.py, map.sh, route.sh and finish.sh. J uses the wider internal layout. The G and H base stages share the [LPDDR4 controller integration](physical/README.md). K extends G. Vendor IP and licensed synthesis tools stay on the workstation. The initial G and H placements disclosed conflicting pin settings. The subsequent stages distinguish the corrected pins from further fixes to reset release, the programming clock and DMA telemetry.

For a new copy, follow the design's board staging in an empty build tree. The release scripts expect the preserved baseline K and H checksums and the already generated vendor IP. The following steps regenerate new private copies in order, using a separate project copy rather than modifying the evidence presented in the notebook.

```bash
python3 -B E/physical/release/prepare.py KH
for a in K H; do
    python3 -B E/physical/cdc/stage.py "$a/build/release/rtl"
    python3 -B E/physical/cdc/apb.py "$a/build/release" "$a/build/apb"
done
bash E/physical/release/dma.sh
python3 -B E/physical/release/monitor.py
for a in K H; do
    bash E/physical/release/sim_dma.sh "$a"
    python3 -B E/physical/release/check.py "$a" --dma
    bash E/physical/release/map_dma.sh "$a"
    python3 -B G/audit.py --map "$a/build/map5"
done
```

The 250 MHz DMA and 83⅓ MHz codec/AXI run from the application PLL. The dedicated APB clock is 62.5 MHz. The PHY uses a separate 100 MHz reference. The scoped CDC commands cover asynchronous assertion on the reset synchronizers and a bounded data path on the B response FIFO. This preserves timing through reset release and the codec. See FPGA-IPUG-02127-2.2 sections 2.4.1.2 and 7.2.2 for write leveling and calibrated PHY paths, and Table 4.1 for pclk_i and the reset delay. Board proof requires real traffic because fabric STA cannot test DRAM training.

To rebuild map6 from the DMA stage, run bash E/physical/release/near.sh K and the corresponding H command with fresh destination folders. This changes only board_top.sv and bridge_top.sv. A local two-stage APB head precedes the original release chain. The transmit queue computes refill before testing ready. Reproduce the [TX proof](physical/tx/README.md) with bash E/physical/tx/verify.sh and compare mapped paths with python3 -B E/physical/tx/inspect_map.py K/build/map5 K/build/map6 H/build/map6. Run python3 -B G/audit.py --map K/build/map6 and its H counterpart before routing. The original timing constraints remain in force.

Hardware operation is separate from the offline commands. Keep the camera lock, driver version, physical target, PCIe link width and image digests in the existing build/paired_session.sh preflight. Use only a routed candidate with all three corners passing, no pulse-width errors, a clean DRC and reviewed pin/coverage checks. The wrapper uses volatile SRAM and automatically returns the bench to the original r7s8 image, including a driver and JTAG check. Physical evidence lives in evidence/session-paired* with independently checked restore logs. LPDDR4 counters are read only after a completed request, using an isolated reader with no resource writes or permanent permission changes. A successful map or simulated transaction never counts as a physical trial.

For the LPDDR4 path, the snapshot acquisition follows the shared packet-ready timestamp. The host validates each completed frame ID and generation, including across changes of scene. snapshot_ns covers IPC, read-only MMIO, mapping and validation. Observed throughput includes the time spent collecting this telemetry. Counts of 32-byte AXI data beats include the full verification read. Bandwidth at 30 Hz is the payload needed for playback. Observed payload bandwidth uses the actual submission interval. Neither measures the electrical bus duty cycle.
