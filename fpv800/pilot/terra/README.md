# H11 LPDDR4 rate and detail checks

These are simulation and CPU calibration results on short flight prefixes. The board image has a separate routing and timing process. The software and hardware paths share the same codec files. DMA scheduling, real LPDDR4 timing and full end-to-end latency require separate measurements.

## Reproduction

Run in `pilot/terra` with the original sources and the repository's scoring environment. Reuse the hash-checked binaries to inspect this run.

```bash
source env.sh
sha256sum --check filter.sha256 build/H11/binary.sha256
(cd build/H11/rtl && sha256sum --check --quiet ../sources.sha256)
terra_cpu report.py
terra_cpu confirm.py
terra_cpu budget.py
terra_cpu gates.py
```

For an independent run use a fresh copy with the same relative layout, empty `results` and `build` directories. Preserve the files with recorded hashes in this run. The two build scripts use the existing local Verilator container.

```bash
mkdir -p results build
source env.sh
bash build-filter.sh
bash build-h.sh
terra_cpu validate_filter.py
terra_cpu check.py
terra_cpu simulate.py -n 30
terra_cpu simulate.py -n 60 --methods e j b d
terra_cpu report.py
terra_cpu confirm.py
terra_cpu budget.py
terra_cpu gates.py
```

`simulate.py` reuses completed scene directories after checking the binary and frame CSV hashes. All images, encoder output and reference buffers exist only during each temporary replay.

## What was checked

* `prepare_h.py` compares the H11 sources to the stretch image, applies the common `pilot/sol/stage.py` to private files and checks the precise source changes. `report.py` compares all 22 simulated RTL files with the new H map inputs and the separate candidate manifest. Simulation probes live entirely in the test wrapper and driver.
* The native 854×480p30 profile sets a 3,186-byte tile threshold and keeps 7,163 as the allocation selector. A 64-byte allowance gives a nominal 3,250-byte AV1 packet goal. Each AQ15 picture has 640 central blocks at 12,288, 980 visible outer blocks at 4,547 and 172 padded blocks at 1,024 in units of 1/4096 byte. AQ9 uses 9,216 and 5,728. Both paths check all 1,792 individual increments and their sum. Feedback is delayed, so this is a target. The rate observation counts all emitted OBU bytes including headers and each sliding window of 30 complete pictures against 98,000 bytes. At 30 Hz that window equals 784,000 bit/s.
* The existing 11-position search includes ±32 horizontal displacement in addition to the 3×3 integer block grid. On inter pictures the test checks all 315,392 search columns and every selected prior word against the previous committed picture. Each new 487,424-byte packed reference is written and read back. Inter pictures read a further 487,424 bytes. The AXI responder models independent stalls, 4 KiB boundaries, response delays and periodic blackouts. It checks data, address, burst, ordering and alternation of the two banks. The recorded MB/s is modeled AXI payload at 30 Hz, excluding bus overhead. Codec time is cycles at 83⅓ MHz with a three-in-four source feed and FIFO backlog. No PCIe or camera timing is inferred.
* Real AV1 decoding uses both dav1d and libaom. Their full coded outputs, including padding, must agree. Repacking each decoder output must reproduce every simulated 272-byte block record and the returned 128-bit check. The separate stress case alternates AQ9 and AQ15.
* Scenes 01 and 02 use the first 30 or 60 frames from the original suite. The host supplies native I420 once prepared with the established Lanczos resampling. There is no FPGA scaler. Key decisions use the unmodified native frames, a 90-frame period and causal cut detection. The encoder uses gain 1, motion cost 5, Q160 and fixed AQ15. `confirmed.json` reports any divergence from the adaptive AQ policy when replaying the measured byte sizes. It also checks the scalar host policy against the actual conditioned frame hashes.
* The quality screen crops the coded picture and uses bicubic display scaling against the original 1080p source. VMAF, VMAF NEG and float SSIM use the decoded output directly. The tracking branch uses the established separate TRACK filter, with five 10-step windows per 60-frame scene starting at 1, 13, 25, 37 and 49. These are prefix comparisons without deadline drops. The 30-frame and 60-frame sets overlap.

## Conditioner j

`filter.cpp` exports the same `adjust(in, out, code, base, prev, start)` ABI used in the host. Pass separate contiguous I420 buffers of 614,880 bytes, code `'j'`, the existing strength in 12…16, and a writable 6,420-byte probe grid per stream. Set start on the first frame. The caller supplies fresh native input and keeps the grid across keys. UV is copied unchanged.

One probe per 8×8 region feeds a nearest match of each 64×32 region against the previous grid over up to 25 translations. Large residuals reduce the local 7×7 detail boost on inconsistent texture. Coherent edges retain most of their boost. Two nonparallel gradients protect junctions. No previous full image or future sample is required.

The AVX2 code matched both a separate Python oracle and a scalar C++ build on 18 synthetic frames, including translated corners. A further 270 natural frames from 01, 02 and 03 matched the scalar build byte for byte, including the grid and chroma. In the interleaved CPU probe, j took 0.167–0.186 ms median and 0.243–0.256 ms p95 across the clips. The e control took 0.120–0.138 ms median. This measures host conditioning only. The b and d controls add 2 or 4 strength units to e.

## Results and interpretation

The matched budget check in [budget.csv](results/budget.csv) reuses earlier H11 simulation results with a verified identical input hash and key sequence. On the first 30 pictures of 01 the revised threshold reduced the AV1 total from 98,610 to 96,252 bytes. The number of packets above 3,250 fell from 28 to zero. The tradeoff was 0.178 VMAF. Scene 02 was already below the rate limit and lost 0.524 VMAF.

Across the two 60-frame prefixes, the motion and corner variant j raised VMAF by 0.071, lowered NEG by 0.047 and raised SSIM by 0.00042 versus e. Tracking recovered 53 of 1,179 reference tracks versus 47. The difficult scene 01 had only 2 matches versus 1 out of 489. A small change in highly correlated prefixes is weak evidence for deployment. Use the longer paired board trials to decide.

[gates.csv](results/gates.csv) compares the magnitude of the luma change relative to the native input, after rounding and clipping. On 01, j reduced the change on 14.73% of pixels and increased it on 5.60%. The comparable proportions on 02 were just 1.33% and 1.16%. This checks practical selectivity without assuming that all high-gradient regions are useful corners.

[paired.csv](results/paired.csv) contains means, packet peaks, rolling-window peaks, codec-only cycle estimates and tracking totals. [identity.json](results/identity.json) and [confirmed.json](results/confirmed.json) record source, binary and input identity and independent replays of the host policy. Frame CSVs contain raw measurements. No raw, encoded or reconstructed images are required for this report.

### Matched H11 screen

All four 60-frame presets agreed with the pilot policy when fed their respective measured packet histories. No low-rate fallback was triggered. Across 480 coded pictures each decoder reproduced all 233,963,520 packed LAST bytes. All 248 sliding windows passed.

| Preset | VMAF | NEG | SSIM | TRACK matches / 1,179 | Largest packet B | Peak 30 frames B |
|---|---:|---:|---:|---:|---:|---:|
| e control | 23.361 | 19.130 | 0.78620 | 47 | 3,239 | 96,282 |
| j motion and corners | 23.432 | 19.083 | 0.78662 | 53 | 3,238 | 96,286 |
| b boost +2 | 23.754 | 18.865 | 0.78376 | 50 | 3,240 | 96,293 |
| d boost +4 | 24.145 | 18.676 | 0.78214 | 42 | 3,242 | 96,302 |

The largest boost led on ordinary VMAF and ranked last on NEG, SSIM and tracking. For piloting I would advance j alongside the control. The short screen cannot establish a robust tracking gain or rank physical latency.
