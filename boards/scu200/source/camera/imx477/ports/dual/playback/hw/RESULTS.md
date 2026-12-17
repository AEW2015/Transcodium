# Full drone flights on SCU200 Rev B

[Reproduce the run](README.md) · [Notebook](../../../../camera-drone-lpddr.ipynb) · [Measurements](hardware.csv) · [Stream and image hashes](hardware.json) · [Routed design](ROUTED.md)

On 16 December 2026 the SCU200 encoded **7,432 paired 1080p frames at 30.000 fps** with no missing IDs, pixel mismatches or extended frame intervals. The three flights ran from beginning to end. AV2 used **29.49% fewer native bytes** than AV1, with 0.58 higher mean VMAF across all frames. **All three full-flight means fell short of the AV2 target above 90.**

## Full flights

Each row compares both encoders on the same frames. The aggregate weights every frame equally. The peak is the largest sliding 30-frame bitrate within a flight. Rate includes codec headers and excludes IVF, raw data, PCIe framing and preview compression.

| Flight | Seconds | Frames | AV1 Mb/s | AV2 Mb/s | AV1 VMAF | AV2 VMAF | AV1 peak Mb/s | AV2 peak Mb/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Washington coast | 103.27 | 3,098 | 10.22 | 6.05 | 85.96 | 84.03 | 17.69 | 11.69 |
| Rocky Mountains | 103.33 | 3,100 | 25.07 | 18.71 | 80.40 | 83.12 | 37.39 | 32.67 |
| Calvillo | 41.13 | 1,234 | 22.46 | 16.14 | 74.42 | 75.93 | 24.50 | 18.61 |
| **All frames** | **247.73** | **7,432** | **18.45** | **13.01** | **81.72** | **82.31** | **37.39** | **32.67** |

AV2 reduced bitrate on every flight and improved mean quality on two. On the coast it saved 40.81% at a cost of 1.93 VMAF points. Across all flights 1,139 AV2 pictures (15.33%) and 1,307 AV1 pictures (17.59%) scored strictly above 90. These are single operating points using adaptive AV2 Q128 and an AV1 key AC cutoff of 96. An equal-quality savings estimate would require a quality sweep.

## Slow and fast sections

These preselected four-second windows retain the state and VMAF history of the full flight. The [selection method and credits](../README.md#footage-and-preparation) describe how image motion was measured. Apparent motion, texture and contrast vary together. The figures describe image motion in pixels per frame, independent of actual aircraft speed.

| Section | Start (s) | Motion (px/frame) | AV1 Mb/s | AV2 Mb/s | AV1 VMAF | AV2 VMAF | AV2 keys / 120 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Calvillo town | 3.0 | 0.33 | 24.25 | 17.86 | 74.75 | 75.52 | 120 |
| Coast slow | 89.5 | 5.60 | 7.74 | 4.26 | 83.36 | 80.72 | 45 |
| Coast fast | 32.5 | 13.50 | 9.95 | 6.20 | 89.36 | 87.42 | 49 |
| Rockies slow | 40.0 | 4.23 | 29.96 | 24.54 | 68.88 | 76.20 | 120 |
| Rockies fast | 49.0 | 15.20 | 35.98 | 30.51 | 93.09 | 99.17 | 120 |

The fast Rockies section was the only selected window where every AV2 frame exceeded 90. The full flight still had a fifth percentile of 68.47. Both fast sections used more bits than their slow counterparts. Even the slow town scene needed more AV2 bits than the fast coast section.

**Keyframes accounted for 88.55% of AV2 bytes** and 5,433 of its 7,432 frames. For each flight, the busiest second of each stream contained 30 keys. The AV2 peaks began at 20.53 s on the coast, 48.47 s in the Rockies and 0 s in Calvillo. The next experiment should count the reasons for each key and test a more compact on-chip reference. The current 32 KiB AV2 exception store forces another key when it cannot retain an exact anchor. These captures identify keyframes but do not distinguish every trigger.

## Measured latency

| Measurement in ms | Minimum | Median | 95th percentile | Maximum |
|---|---:|---:|---:|---:|
| AV1 first entropy byte | 0.2284 | 0.2288 | 0.4579 | 0.4588 |
| AV2 first entropy byte | 0.2283 | 0.2291 | 0.9796 | 0.9796 |
| AV1 last entropy byte | 15.90 | 16.40 | 20.32 | 26.21 |
| AV2 last entropy byte | 15.77 | 16.09 | 19.84 | 25.64 |
| Host submission to paired result | 38.69 | 58.43 | 62.79 | 65.12 |

FPGA cycles start with the first accepted planar word. The host measurement includes upload, queueing behind an outstanding frame, hardware encoding, paired raw and coded readback, and host scheduling. These intervals overlap. Source preparation, camera exposure, decoding, scoring and display are outside these measurements. The diagnostic returned 25.78 GB over PCIe after 30.82 GB of input. Overlapping two jobs sustained 29.998 fps including queue fill and drain.

## Test conditions and checks

* The physical board ran the yuy8 image from commit `f3839f6` with PCIe Gen3 ×4. The host refilled two 4 MiB LPDDR5 input slots, and two more slots held diagnostic results. The FPGA read every picture from LPDDR5. The host must remain connected because each packed flight exceeds the board's 4 GiB. The codec references remained on chip.
* The [source conversion](media/README.md) preserved each whole timeline at 30 fps. It repeats some 23.976 fps coast samples and skips some 59 fps Rockies samples. The frame count and drop checks apply after this conversion. The host verified the padded I420 returned by the FPGA for each picture against its input, including frame order.
* After capture, stock AVM v1.0.0 and FFmpeg/libdav1d decoded the native streams. The scorer compared every 1920 × 1080 visible frame against the verified source using libvmaf vmaf_v0.6.1. The H.264 side-by-side movies are scaled viewing copies with rate and quality overlays.
* A separate three-frame hardware run matched the simulated streams and decoded pixels. Five independently initialized 30-frame hardware runs also matched both simulated IVF files byte for byte. These 153 extra frames are excluded from the flight tables. The [prior tuning study](../DRONE.md) used short simulations.
