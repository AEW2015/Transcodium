# Full drone flights on SCU200 Rev B

[Reproduce the run](README.md) · [Notebook](../../../../camera-drone-lpddr.ipynb) · [Measurements](hardware.csv) · [Stream and image hashes](hardware.json) · [Routed design](ROUTED.md)

On 16 December 2026 the SCU200 encoded **8,703 paired 1080p frames at 30.000 fps** with no missing IDs, pixel mismatches or extended frame intervals. The four flights ran from beginning to end. AV2 used **29.90% fewer native bytes** than AV1, with 0.66 higher mean VMAF across all frames. **All four full-flight means fell short of the AV2 target above 90.**

## Full flights

Each row compares both encoders on the same frames. The aggregate weights every frame equally. The peak is the largest sliding 30-frame bitrate within a flight. Rate includes codec headers and excludes IVF, raw data, PCIe framing and preview compression.

| Flight | Seconds | Frames | AV1 Mb/s | AV2 Mb/s | AV1 VMAF | AV2 VMAF | AV1 peak Mb/s | AV2 peak Mb/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Washington coast | 103.27 | 3,098 | 10.22 | 6.05 | 85.96 | 84.03 | 17.69 | 11.69 |
| Rocky Mountains | 103.33 | 3,100 | 25.07 | 18.71 | 80.40 | 83.12 | 37.39 | 32.67 |
| Calvillo | 41.13 | 1,234 | 22.46 | 16.14 | 74.42 | 75.93 | 24.50 | 18.61 |
| [FPV freestyle](#fpv-freestyle) | 42.37 | 1,271 | 13.09 | 8.73 | 80.37 | 81.49 | 23.41 | 18.13 |
| **All frames** | **290.10** | **8,703** | **17.67** | **12.38** | **81.53** | **82.19** | **37.39** | **32.67** |

AV2 reduced bitrate on every flight and improved mean quality on three. On the coast it saved 40.81% at a cost of 1.93 VMAF points. Across all flights 1,440 AV2 pictures (16.55%) and 1,563 AV1 pictures (17.96%) scored strictly above 90. These are single operating points using adaptive AV2 Q128 and an AV1 key AC cutoff of 96. An equal-quality savings estimate would require a quality sweep.

## FPV freestyle

[Stickbro’s Freestyle Boot Camp Challenge 2](https://tube.tchncs.de/videos/watch/465a43ca-bef4-49a7-9f42-f22326f03d3a) added five maneuvers to the hardware test. The full clip ran on the same SCU200 yuy8 image at 30.000 fps. Both streams decoded, and the host verified all 1,271 returned raw images. AV2 used **33.34% fewer bits** with **1.11 higher mean VMAF** than AV1. Only 301 AV2 pictures scored above 90. The busiest AV2 second started at 24.97 s in the tree section. All 30 pictures in that second were keys.

| Four-second section | Start (s) | Motion (px/frame) | AV1 Mb/s | AV2 Mb/s | AV1 VMAF | AV2 VMAF | AV2 keys / 120 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Yaw spin | 2 | 61.67 | 12.68 | 8.20 | 80.16 | 82.03 | 65 |
| Inverted yaw | 8 | 32.12 | 8.96 | 5.41 | 82.47 | 83.57 | 56 |
| Roll | 14 | 27.82 | 9.70 | 5.75 | 77.70 | 80.19 | 60 |
| Flip | 20 | 42.44 | 9.29 | 5.33 | 81.02 | 82.66 | 59 |
| Vanny roll sequence | 36 | 67.66 | 12.21 | 9.10 | 81.92 | 86.72 | 88 |

The full-flight result includes the opening and closing titles. Between 2 and 40 seconds AV2 averaged 9.04 Mb/s and 82.64 VMAF, compared with 13.15 Mb/s and 79.67 VMAF for AV1. The [source and motion notes](media/README.md#fpv-freestyle) explain the 25 to 30 fps conversion and manual selection. Each window contains 20 repeated adjacent pairs. The Vanny roll sequence includes an edit. Use the yaw spin for a continuous high-motion sample. The optical-flow measure includes camera rotation.

## Original slow and fast sections

These preselected four-second windows retain the state and VMAF history of the full flight. The [selection method and credits](../README.md#footage-and-preparation) describe how image motion was measured. Apparent motion, texture and contrast vary together. The figures describe image motion in pixels per frame, independent of actual aircraft speed.

| Section | Start (s) | Motion (px/frame) | AV1 Mb/s | AV2 Mb/s | AV1 VMAF | AV2 VMAF | AV2 keys / 120 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Calvillo town | 3.0 | 0.33 | 24.25 | 17.86 | 74.75 | 75.52 | 120 |
| Coast slow | 89.5 | 5.60 | 7.74 | 4.26 | 83.36 | 80.72 | 45 |
| Coast fast | 32.5 | 13.50 | 9.95 | 6.20 | 89.36 | 87.42 | 49 |
| Rockies slow | 40.0 | 4.23 | 29.96 | 24.54 | 68.88 | 76.20 | 120 |
| Rockies fast | 49.0 | 15.20 | 35.98 | 30.51 | 93.09 | 99.17 | 120 |

The fast Rockies section was the only selected window where every AV2 frame exceeded 90. The full flight still had a fifth percentile of 68.47. Both fast sections used more bits than their slow counterparts. Even the slow town scene needed more AV2 bits than the fast coast section.

**Keyframes accounted for 87.13% of AV2 bytes** and 6,255 of its 8,703 frames. For each flight, the busiest second of each stream contained 30 keys. The AV2 peaks began at 20.53 s on the coast, 48.47 s in the Rockies, 0 s in Calvillo and 24.97 s in freestyle. The next experiment should count the reasons for each key and test a more compact on-chip reference. The current 32 KiB AV2 exception store forces another key when it cannot retain an exact anchor. These captures identify keyframes but do not distinguish every trigger.

## Measured latency

| Measurement in ms | Minimum | Median | 95th percentile | Maximum |
|---|---:|---:|---:|---:|
| AV1 first entropy byte | 0.2284 | 0.2288 | 0.4579 | 0.4588 |
| AV2 first entropy byte | 0.2283 | 0.2291 | 0.9796 | 0.9796 |
| AV1 last entropy byte | 15.90 | 16.31 | 20.04 | 26.21 |
| AV2 last entropy byte | 15.77 | 16.04 | 19.61 | 25.64 |
| Host submission to paired result | 38.45 | 58.39 | 62.72 | 65.12 |

FPGA cycles start with the first accepted planar word. The host measurement includes upload, queueing behind an outstanding frame, hardware encoding, paired raw and coded readback, and host scheduling. These intervals overlap. Source preparation, camera exposure, decoding, scoring and display are outside these measurements. The diagnostic returned 30.13 GB over PCIe after 36.09 GB of input. Overlapping two jobs sustained 29.998 fps including queue fill and drain.

## Test conditions and checks

* The physical board ran the same yuy8 image for all four clips. The FPGA build used PCIe Gen3 ×4. The original local source revision `f3839f6` corresponds to `1faef1d` on this branch for the replay design. The host refilled two 4 MiB LPDDR5 input slots, and two more slots held diagnostic results. The FPGA read every picture from LPDDR5. The host must remain connected because each packed flight exceeds the board's 4 GiB. The codec references remained on chip.
* The [source conversion](media/README.md) preserved each whole timeline at 30 fps. It repeats some 23.976 fps coast and 25 fps freestyle samples and skips some 59 fps Rockies samples. The frame count and drop checks apply after this conversion. The host verified the padded I420 returned by the FPGA for each picture against its input, including frame order.
* After capture, stock AVM v1.0.0 and FFmpeg/libdav1d decoded the native streams. The scorer compared every 1920 × 1080 visible frame against the verified source using libvmaf vmaf_v0.6.1. The H.264 side-by-side movies are scaled viewing copies with rate and quality overlays.
* A separate three-frame hardware run matched the simulated streams and decoded pixels. Five independently initialized 30-frame hardware runs also matched both simulated IVF files byte for byte. These 153 extra frames are excluded from the flight tables. The [prior tuning study](../DRONE.md) used short simulations.
