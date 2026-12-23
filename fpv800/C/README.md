# C and D • Transcodium AV1 with internal reference memory

This branch puts B’s reconstructed LAST picture in LFCPNX-100 RAM. View the [hardware report](results/report.html), [executed notebook](results/On-chip-AV1.executed.ipynb), [playback and live packet inspector](results/viewer.html), [C memory diagram](results/onchip.pdf) and [D transfer diagram](results/transport-map.pdf). Open the HTML files locally after extracting the archive. The MP4 comparisons play independently. Each uses an H.264 viewing encode of the original AV1 decoder output. The actual [camera elementary stream](results/camera-480p30.obu) retains coded edge padding. Crop its top-left 854 × 480 for display at 30 fps.

## D with programmable keyframes

Start with the [decision](results/decision.md), [frame-by-frame key transition](results/key-detail.jpg), [loss comparison](results/key-recovery.mp4), [recovery timeline](results/keyframes.pdf), [paired transport replay](results/transport.mp4) and [camera recording](results/camera-D.mp4). The camera elementary stream and packet inspector use the first D 480p live run. The viewer needs the adjacent media. The notebook and report have the plots and camera stills embedded.

* [D design](../D/IMPLEMENTATION.md) documents the map, route and source staging. [Reusable buffers](fast/README.md) and [transfer simulation](latency/README.md) describe the separate host and FPGA changes. D uses the same local LAST layout as C. Its padding overlaps PCIe input and output. It still requires a host for transport and AV1 headers.
* [D programming](results/paired-D-trial-receipt.json), [restoration](results/paired-D-rollback-receipt.json), [post-session check](results/paired-D-restore.log) and [acquisition log](results/paired-D-capture.log) cover 134 physical trials. [Retest validation](results/retest-validation.csv) covers the matched subset of 69 recordings on C and 69 on D. The additional D recordings are 64 key schedule trials and one cut trial. The [key checks](../D/keys/README.md) cover those 65 plus the overlapping controls. [Placement and timing](results/implementation.csv) includes the four separate images.
* Compare [16-scene profiles](results/comparison.csv), [per-clip comparisons](results/retest-deltas.csv), [live measurements](results/retest-camera.csv), [30 fps radar](results/radar-transport.pdf), [keyframe quality](results/keyframes.csv), [actual AV1 headers](results/keys-headers.csv), [extended losses](results/extended-loss.csv) and [task counts](results/key-tasks.csv). The source and native input hashes gate the file comparisons. The live captures differ. The chart is stationary.
* The [key selection code](../D/bench/key_policy.py) uses coded-picture counts. The return request and cut event are explicit test stimuli. No automatic detector or bidirectional radio is implemented. Packet removal runs against recorded AV1. All key schedule variants use D at 480p. The other D resolution and both live resolutions use a key interval of 30.

## Earlier C evidence

* [Programming](results/trial-receipt.json), [rollback](results/rollback-receipt.json), [post-session inspection](results/restore-C.log) and [timing audit](results/audit.json) apply to this physical board. A and B are archived physical baselines. [The map, clocks and timing runs](IMPLEMENTATION.md) document what went into the image.
* [Profiles](results/profiles.csv), [per-scene records](results/scenes.csv), [paired differences](results/paired.csv), [camera sessions](results/sessions.csv), [pooled camera](results/camera.csv), [memory and timing](results/implementation.csv), [source manifest](results/manifest.csv) and [native input checks](results/inputs.csv) are machine readable. Profile rows exclude the camera. Raw logs, AV1 packets and camera frames are in the local evidence directories.
* The **board** and **boardC** groups use the first 30 ticks of the same 16 videos plus a common camera recording. The **confirm** and **boardC-extended** groups use ticks 405–494 without competing quality analysis. The **boardC-full** group encodes all 16 files from beginning to end at both sizes. There is no matched full-file B capture. Six **boardC-live** runs and **boardC-endurance** use separate live inputs. Credit and loop periods follow the source manifest.
* [Protocol checks](results/checks.json) recompute byte counts and presentation deadlines in integer time. The protocol checker’s core-match flag applies to the earlier A/B evidence. [Paired results](results/paired.csv) compare C to B hardware directly. The C-only **b_sim_equal** field compares with the idealized B core for the short windows. [Reference verification](results/last.json) checks the two independent uncropped decodes against every hardware write signature. [RAM tests](RAM.md), [DMA requester simulation](verify/README.md) and [codec-only parity](results/parity.csv) are separate simulation evidence.
* [Motion search](motion/README.md) is a separate selector prototype and feasibility study. C only uses the previous collocated block. Vector syntax, motion-compensated reconstruction and stripe buffering have yet to be integrated.

## Rebuilding and verification

The local source base is Transcodium-CertusPro-AV1 commit `60868099b4abf2f788a03e3ea7abb7b4c8f450b6`. The archive is a measurement snapshot with changes for that checkout. It omits the base checkout, licensed tools, device IP, driver, bitstreams, raw source files and full-length compressed replays. The scripts use the local Transcodium bench, the existing Python environment, A/B assets and the same Radiant and simulation containers. The notebook itself uses only the files in the results folder and a Jupyter Python kernel. The package manifest is relative to the fpv800 directory.

From fpv800, set PY to the notebook environment’s Python interpreter with the matching FFmpeg alongside it, then run these offline checks.

```bash
sha256sum -c --quiet C/results/SHA256SUMS
bash C/ram_test.sh
bash C/lifecycle.sh
bash C/codec.sh
"$PY" -B C/compare.py
"$PY" -B C/bench/evaluate.py --selftest
```

Follow the [requester test procedure](verify/README.md) and [implementation procedure](IMPLEMENTATION.md) in a fresh work tree. Before any new acquisition, prepare the native inputs with `"$PY" -B C/bench/full.py`. The full campaign uses the board-specific `C/session.sh` with design C, the selected route directory, its matching map, the reviewed image digest and `--full`. It requires the identified idle host and driver, checks the original image, releases and re-enumerates the PCIe endpoint, changes volatile SRAM and restores r7s8 on exit. Existing trials block acquisition to protect evidence. Use a fresh evidence directory for a new campaign while retaining the required A/B references. The results notebook never programs hardware.

For the paired retests the generated acquisition scripts are preserved in each build folder. Stage new scripts with D/bench/stage.py only in a separate test checkout. The scripts bind to the board-specific hardware and the locally reviewed preflight files. The offline analysis below assumes the full local evidence set, tools, original checkout, images and restoration logs for all runs. To repeat only the notebook checks, execute the existing notebook in C/results using Jupyter.

```bash
bash C/bench/post.sh
bash D/bench/reevaluate.sh D
bash D/bench/reevaluate.sh C
"$PY" -B D/bench/paired_report.py
"$PY" -B D/keys/verify.py -j 2
"$PY" -B D/keys/controls.py
"$PY" -B D/bench/extended_loss.py
"$PY" -B D/bench/key_measure.py
"$PY" -B D/bench/key_tasks.py
"$PY" -B D/bench/key_detail.py
python3 -B D/bench/key_chart.py
python3 -B D/bench/diagram.py
"$PY" -B D/bench/media.py
"$PY" -B C/bench/viewer.py
"$PY" -B C/bench/book.py
"$PY" -B C/bench/package.py
```

The notebook reads the reviewed recommendation in results/decision.md. Revisit it after changing any experiment. Pooled percentiles in profiles.csv use all packets for each group. Camera output fps uses completion intervals. The wall rate additionally includes the first captured picture’s processing time. Absolute FPS from unpaced files is a throughput measurement. Deadline calculations use measured service times with fixed 30 Hz file ticks or the actual camera timestamps.
