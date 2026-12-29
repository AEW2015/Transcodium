# Flight benchmark

All measurements here use 320×240, planar 8-bit I420 at 30 Hz. The matched comparison uses 38 one-second starts across Bando, Freestyle Peak, Mountain Drive and Millennium Force. The [paired table](starts.csv) identifies every source and native elementary stream by SHA-256. Raw footage and video payloads are excluded. Source materials must be obtained separately. Weights are equal across titles after averaging each title's starts. Counts of missed rapid tracks are pooled.

| Method | Mean kb/s | VMAF | VMAF-NEG | Severe misses | Severe rate, equal titles |
|---|---:|---:|---:|---:|---:|
| AVM software | 82.05 | 65.073 | 63.108 | 2,008 | 20.30% |
| Guard hardware | 81.86 | 50.778 | 48.568 | 4,768 | 29.78% |
| Foil simulation | 81.90 | 53.048 | 49.469 | 2,892 | 21.75% |

[All metrics](quality.csv) include plane PSNR, SSIM, start/end VMAF, directional errors and repeated motion errors. AVM is a one-pass, zero-lookahead, CPU 9 low-delay encoder run offline. Its measured length is a per-start ceiling. A strict match must use 9,975–10,500 native bytes, at least 98% and at most 100% of AVM's bytes, with at most 2,100 bytes queued. The FPGA is given this ceiling before the start. Software wall-clock latency is not matched.

A source tracker uses 16×16 interior patches with ±24-pixel integer search and uniqueness and contrast checks. Motion of at least eight pixels qualifies as rapid. The tracker independently searches the same coordinates in each native decode. A severe miss has Euclidean motion error above three pixels. The 18,685 patches are mostly from Bando. Report the title average alongside pooled counts. These proxies do not measure human steering response.

## Physical validation

Guard used 65,752 LUTs, 36,104 FFs, 164 embedded RAMs, seven large RAMs and 133 DSPs. The historical Radiant 2026.1 route had 99.9967% timing coverage and minimum reported hot setup, cold setup and cold hold slack of 0.057, 0.033 and 0.012 ns respectively. The reviewed SRAM image SHA-256 was `e87361fda030f93c10840dea40a38662d65deb1f10b110e0432dc684dc95f6b2`.

The two December 29 Guard replays each reproduced 2,310 expected native packets. They include the same 1,140 matched pictures and additional inputs. Release-to-return time includes host dispatch and DMA and excludes sensor and display latency.

| Replay | Mean ms | p99 ms | Max ms | Missed 33.33 ms deadlines |
|---|---:|---:|---:|---:|
| First | 22.51 | 25.32 | 40.25 | 1 |
| Repeat | 22.50 | 25.30 | 26.79 | 0 |

The first run missed u3901 picture 26. The repeated frame took 24.18 ms. The cause remains unresolved. [Timing summary](hardware.csv) and [per-frame evidence](timing.csv) cover both runs. Neither run establishes a worst-case deadline guarantee.

## Recompute tracking on one start

Compile on x86-64 with assertions enabled. Use the same raw source and a 30-frame visible I420 decode. The script does not transcode or resize the input.

```bash
mkdir -p build
c++ -std=c++17 -O3 tests/patches.cpp -o build/patches
python3 -B tests/tracks.py source.i420 decoded.i420
```

The [standalone build checks](smoke.json) cover both profiles using the generated pattern and the h01 flight start. Each control reproduced the reference native stream on h01. All four visible reconstructions matched stock avmdec.
