# F11 net payload experiments

The direct Verilator wrapper covers the 11-way search, on-chip LAST memory, transform, skip, rate control and AV1 entropy path. It models native 854 × 480 I420 input with 64 spacer words per block. Its cycle count excludes PCIe, host processing and RF transmission. Independent board measurements govern actual latency.

## Source

`stage.py` validates both changed source files by their SHA-256 digests before modifying private copies of the 11-position FPGA designs. Only the 480p30 ingress profile changes. Its tile budget falls from 3,269 to 3,186 bytes. The nominal AV1 packet target is 3,250 bytes. The 7,163 step identifier still selects the 480p30 controller. Both paths keep Q160 on the serialized stream.

| AQ | Center, 640 blocks | Visible outer, 980 blocks | Fully padded, 172 blocks | Target in bytes |
|---|---:|---:|---:|---:|
| 15 | 12288 | 4547 | 1024 | 3050.905 |
| 9 | 9216 | 5728 | 5728 | 3051.000 |

Increments are in units of 1/4096 byte. Each total falls by about 83 bytes. Padding suppression remains enabled on AQ15. Entropy output lags transform dispatch, so these targets do not constitute hard limits. Each signed sender must enforce 98,000 bytes per rolling second including the complete AV1 payload. The simulation checks 30-frame windows at a nominal 30 Hz. The separate host gate controls wall-clock emissions.

## Reproduction

Run from `fpv800/pilot/sol`. The simulator build uses the preinstalled Verilator image offline. The scoring commands need the local reference footage and existing Python environment.

```bash
bash build.sh
bash run.sh measure.py 11:5:90 --frames 90 --jobs 2
bash run.sh measure.py 11:5:90 --frames 90 --jobs 2 --policy low
bash run.sh measure.py 11:5:90 --frames 90 --jobs 2 --policy price
bash run.sh probe.py 2 5:0 5:1 5:2 5:4 6:0 7:0
bash run.sh equivalence.py
bash run.sh stress.py
python3 -B paired.py
python3 -B verify.py
```

The first three commands after the build encode the first 90 pictures of both flight clips. The baseline uses fixed AQ15. The low-activity test changes to AQ9 below a trailing eight-packet mean of 2,650 bytes and exits above 2,920. The price test lowers cost code 5 to 4 above a trailing eight-packet mean of 3,000 bytes. Histories clear on key pictures.

The 60-picture probes use the production adaptive rule with thresholds of 1,800 and 2,450 bytes. Probe arguments give motion price and additional conditioner strength. Control gains are 12–16 before the local edge adjustment of up to ±4. Chroma remains unchanged at the input. The flow reproduces the tracking filter on five 11-picture windows per clip, beginning at ticks 1, 13, 25, 37 and 49. Sparse track matches are descriptive. They do not establish a change in piloting safety.

Each completed run stores CSV metrics and digests. Repeating the commands checks and reuses these records. A fresh copy without prior scenario result directories forces recomputation. Both libdav1d and libaom decode the complete coded geometry. Every LAST byte is checked, including padded blocks. Metrics use the visible 854 × 480 decoded picture upscaled by bicubic interpolation to the original 1920 × 1080 reference. VMAF, VMAF NEG and SSIM precede receiver processing. Temporary AV1 streams and simulated LAST writes leave no video files after each trial.
