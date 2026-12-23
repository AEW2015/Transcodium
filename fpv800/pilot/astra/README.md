# Receiver experiments at 784 kb/s

The receiver operates on the displayed 854 × 480 I420 output after ordinary AV1 decoding and cropping. Both FPGA architectures use the same receiver. It changes no payload bytes or prediction references. The training files in `train` and `movement` use the first 270 frames of hardware sweep clips only. They are calibration evidence. The independent full runs and reserved comparisons belong in `../records`.

## Measurements

- `score.py TRIAL --control --tasks --output REPORT` expects the previously scored directory while `stream.obu` and its reference remain accessible. Call through `./run.sh` from this directory for the local CPU-pinned environment. The optional `--verify` independently remeasures the identity-copy VMAF, NEG and SSIM even where its selected frames equal the original unfiltered timeline. Identity PSNR is always measured independently.
- `current` is the frozen steep12 filter, `filter` is the local selection, `copy` is a timed identity copy and `track` is the existing tracker-only denoiser. Each path has its own serial receiver queue. Processing starts at the later of the modeled link arrival and that path's preceding finish. Receiver time includes the native frame operation and Python call overhead. The latency model excludes decoding, display conversion, physical transmission, sensor integration, scanout and task execution. Frame selection at each source timestamp plus 50 ms only allows source ticks up through that tick. It holds the previous eligible frame or uses blank before the first eligible picture.
- `trace.py` independently reconstructs the 98 B/ms FIFO from prefix and tail release times. USB camera timing uses the first captured dequeue as the origin. The replay requires matching arrival times, delay, payload counts and selected frames, and verifies per-branch measured queue timing and display changes. The grade wrapper must pin the original 1080p reference against its source manifest. Prefix tuning verifies a SHA-256 digest of exactly the corresponding first 270 source pictures before scoring.
- For each group of four contacting luma sample pairs on a 16-pixel seam, the regional filter uses the decoded image to choose one of two integer correction kernels. It processes vertical boundaries first. Horizontal decisions use the resulting pixels. The last horizontal pair of samples is replicated for selection only. Chroma smoothing and detail parameters match on both paths. The implementation in `adaptive.cpp` includes the same pinned integer postprocessing source as the old paths. Parameters and the selected rule are in `settings.py`. Tuning inputs use the unaltered source for all quality and task measurements.
- `track_branch.py` measures standard tracking on the independently deadline-selected, smoothed branch. It also evaluates a second tracker that predicts image motion between adjacent decoded pictures at 480 × 270, then seeds the original 1920 × 1080 pyramidal LK forward and reverse passes. The similarity prior estimates translation, in-plane rotation and zoom with robust inliers. Failure uses ordinary initialization. This reduction is host-side analysis of decoded output only. The encoder still receives native 854 × 480.
- Both timed trackers detect and follow every decoded corner independently before any reference matching. The ordinary result must equal the established scorer. Both use the unchanged source tracks, initial match within 4 pixels, maximum trajectory mismatch of 4 pixels at every step, and 1.5-pixel forward/backward consistency. Search locations, detection, OCR and source labels are unchanged. `motion_elapsed_ns` gives corner acquisition and ten per-transition coarse, LK and total service times for both trackers. Those wall-clock samples are separate from receiver queue timings and may include contention. `motion_tasks` is an experimental comparison. `split_tasks` continues to use ordinary tracking and the regional display's detector and OCR.

## Reproduction

Run from this folder on the AVX-512 host used by the existing receiver.

```sh
./build.sh
./build_fast.sh
./run.sh selftest.py
./run.sh test_trace.py
./run.sh test_motion.py
./run.sh smoke.py
./run.sh check_fast.py "$FLIGHT_01" "$FLIGHT_02" --out new_exact.json
./run.sh tune.py "$FLIGHT_01" "$FLIGHT_02" --out new_train
./run.sh tune.py "$FLIGHT_01" "$FLIGHT_02" --motion --out new_movement
./run.sh verify.py "$ARCHIVED_RECORD"
./run.sh evidence.py
```

The build uses an offline container and the frozen implementation under `again/terra`. `selftest.py` compares with a NumPy integer oracle and exercises both fixed endpoints byte for byte. `test_trace.py` injects timing, payload and length faults in paced and live traces. `test_motion.py` exercises known motion and blank frames. `smoke.py` generates a synthetic 30-picture AV1 fixture in RAM and runs all four display queues, both trackers and the existing object and text metrics. It needs the existing YOLOX and OCR assets. No synthetic clip is scored as FPGA evidence.

Use `pilot.astra.optimized.Filter` for the measured path and `pilot.astra.receiver.Filter` for the scalar oracle. Both have the same constructor and borrowed-output contract. The SIMD implementation in `fast.cpp` specializes exactly the selected texture threshold of 14. It evaluates 32 neighboring samples at once, transposes vertical contacts into independent four-sample groups and uses signed fixed-point rounding. The scalar profile in `initial/score.py` documents the original calibration replay code. The archived initial result has its original identities and can be checked from the final verifier.

The display screen discards the two endpoints of each 13-picture sample to preserve VMAF motion context. Each clip contributes 44 measurements from four windows beginning at ticks 9, 78, 147 and 216. The separate motion screen uses 24 non-overlapping 11-picture windows. Neither screen models deadlines. Only paired full-timeline replays measure the effect of receiver processing on display eligibility. When payloads are retired, archived trace and receiver receipts remain verifiable via `verify.py`. Rescoring pixels requires replaying the original inputs and hardware configuration.

## Frozen calibration choice

The shared profile is rule 2, threshold 14. Each four-contact group sums the two gradients immediately inside each side of the seam plus the tangential differences along both sides, excluding the seam jump itself. A sum of at least 56 selects mild12. The other groups use steep12. This choice balances the two VMAF measures with small SSIM changes. Across 88 sampled ticks it gained 0.071 VMAF and 0.081 NEG over steep12 with an SSIM change of −0.00009. Using mild12 everywhere gained 0.121 and 0.150 respectively at a cost of 0.00237 SSIM. This was an exploratory training choice. The archived alternatives remain in `training.csv`.

`exact.json` checks the accelerated path against the scalar regional filter for 37 generated patterns and 540 decoded frames. The pre-detail luma, regional count and complete I420 output all matched. On the two 270-picture clips the filter-only vector p95 was 0.376 ms and 0.434 ms, compared with 0.813 ms and 0.858 ms for the initial scalar regional code. These isolated timings differ from the queue replay samples.

The calibration streams used F's existing stretch image, entry `g001c5q15k90a`, with a 784 kb/s release guard. They predate the reduced on-chip payload target. The first clip displayed only 107 of 270 pictures fresh before adding any receiver processing. The second displayed all 270 fresh. Consequently these data alone cannot predict behavior after sender retuning.

| F training replay | Filter p95, ms | 50 ms VMAF | NEG | SSIM | Late / 270 |
|---|---:|---:|---:|---:|---:|
| 01 steep12 | 0.503 | 23.081 | 20.049 | 0.49423 | 164 |
| 01 regional SIMD | 0.414 | 23.049 | 20.046 | 0.49363 | 165 |
| 02 steep12 | 0.389 | 25.890 | 18.382 | 0.87680 | 0 |
| 02 regional SIMD | 0.327 | 26.055 | 18.511 | 0.87688 | 0 |

The regional path gains 0.066 VMAF and 0.063 NEG on average in these paired replays. It loses 0.00026 SSIM and adds one late frame on 01. One run per condition gives little evidence of a practically important advantage. Keep the control in the reserved comparisons.

Across 48 training windows, ordinary LK and all three motion priors each retained 178 of 4,891 source trajectories. Only 519 starting points matched. The similarity prior was used on 361 of 480 transitions and increased tracker wall-time p95 from 31.1 to 36.6 ms on 01 and from 34.0 to 40.4 ms on 02 under concurrent host load. Keep ordinary LK for the tracker path and treat the similarity measurement as diagnostic. The 50 ms display metric excludes this asynchronous task. Costs here do not establish real-time tracker throughput on the intended ground station.

`frozen.json` lists parameter values and exact runtime file digests, relative to the fpv800 folder. `./run.sh evidence.py` checks the retained training data and both paired reports against the archived receipts. `./run.sh smoke.py --live` separately exercises a synthetic USB timeline with two omitted submissions and nonuniform timestamps. Live camera evidence must come from the board sessions.
