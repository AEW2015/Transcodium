# Flight benchmark

All measurements here use 320×240, planar 8-bit I420 at 30 Hz. The matched comparison uses 38 one-second starts across Bando, Freestyle Peak, Mountain Drive and Millennium Force. The [paired table](starts.csv) identifies every source and native elementary stream by SHA-256. Raw footage and video payloads are excluded. Source materials must be obtained separately. Weights are equal across titles after averaging each title's starts. Counts of missed rapid tracks are pooled.

| Method | Mean kb/s | VMAF | VMAF-NEG | Severe misses | Severe rate, equal titles |
|---|---:|---:|---:|---:|---:|
| AVM software | 82.05 | 65.073 | 63.108 | 2,008 | 20.30% |
| Guard hardware | 81.86 | 50.778 | 48.568 | 4,768 | 29.78% |
| Foil simulation | 81.90 | 53.048 | 49.469 | 2,892 | 21.75% |
| Half2 simulation | 81.87 | 53.100 | 49.506 | 2,901 | 21.70% |
| Coast2 simulation | 81.82 | 53.185 | 49.493 | 2,798 | 21.54% |

[All metrics](quality.csv) include plane PSNR, SSIM, start/end VMAF, directional errors and repeated motion errors. AVM is a one-pass, zero-lookahead, CPU 9 low-delay encoder run offline. Its measured length is a per-start ceiling. A strict match must use 9,975–10,500 native bytes, at least 98% and at most 100% of AVM's bytes, with at most 2,100 bytes queued. The FPGA is given this ceiling before the start. Software wall-clock latency is not matched.

A source tracker uses 16×16 interior patches with ±24-pixel integer search and uniqueness and contrast checks. Motion of at least eight pixels qualifies as rapid. The tracker independently searches the same coordinates in each native decode. A severe miss has Euclidean motion error above three pixels. The 18,685 patches are mostly from Bando. Report the title average alongside pooled counts. These proxies do not measure human steering response.

## Half2 decision

Keep Half2 experimental. Its mean VMAF trails AVM by 11.973. On the 33 starts outside the initial five, its VMAF gain over Foil shrinks to 0.002. Relative to Foil, it fixes 1,243 severe errors and creates 1,252 others. Of 1,368 severe Foil errors where AVM is within one pixel, 678 remain severe. Half2 also has 261 fewer tracks within one pixel. Bando, Freestyle Peak and Mountain Drive add 10, 6 and 8 severe errors respectively. Millennium Force removes 15. The small improvement in the equal-title rate depends on that single title.

All 38 starts are included. On v3902 Half2 uses 9,968 bytes of a 10,004-byte cap. This meets the relative rule and misses the absolute minimum by seven bytes. The other 37 pass both rules. No padding is added.

All 1,140 [autonomous core frames](half2-clocks.csv) reproduced the modeled search bitstream and padded reference. Peak core cost is 2,172,711 clocks. The refinement stage peaks at 107,689 clocks and issues 23,465,856 read commands across 1,084 active frames. The read count covers the refinement ports and excludes other traffic. The projected shell maximum of 29.84 ms uses the paired core difference at 75 MHz added to the Foil simulation.

Nine frames exceed the 200,000 extra-clock target. On v3804 frame 29 the remaining budget changes from 208 to 216 bytes, crossing the 210-byte motion threshold. The extra 998,571 clocks include the search that Foil skips. The [eight-start DMA simulation](half2-dma.csv) covers 240 packets, reaches 29.01534 ms and has three paired increments over 200,000. That subset excludes v3804. Both timing series are simulations. The autonomous encoder has no vendor timing closure or board measurement.

## Coast2 decision

This experimental profile combines faster Half2 ranking with one measured chroma trial. All 38 starts pass the rate and queue limits. It reduces severe errors by 94 against Foil, with 91 of that gain on Bando alone. Freestyle Peak adds five errors. The number of tracks within one pixel falls by 238. Coast2 still has 790 more severe errors than AVM. It has 1,264 heading errors versus 616 for AVM and 359 consecutive severe pairs versus 153.

VMAF increases by 0.137 and NEG by 0.024 over Foil. On the 33 starts outside the initial five the changes are +0.072 and −0.023. Weighting all starts equally gives 53.311 VMAF versus 65.390 for AVM. These scores do not support a quality parity claim.

The accelerated motion and chroma combination reproduces all 1,140 modeled packets in autonomous RTL, including visible and padded feedback. Its [full core](coast2-clocks.csv) peaks at 2,171,296 cycles, with the motion refinement stage reaching 86,828 cycles. Increases over Foil exceed 200,000 cycles on 26 pictures. The largest increase is 984,916 on v3804 picture 29. The [DMA simulation](coast2-dma.csv) checks 240 transfers across eight starts including v3804. All finish within 29.336 ms under simulated conditions. Seven exceed the paired increase limit. Coast2 has no routed build or physical board measurement.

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

The [standalone build checks](smoke.json) cover all four profiles using the generated pattern and the h01 flight start. Each control reproduced the reference native stream on h01. All eight visible reconstructions matched stock avmdec.
