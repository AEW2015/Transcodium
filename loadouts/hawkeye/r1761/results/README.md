# R1793 · Native 4K ProRes on HawkEye R1761 seed 37

**The longest continuous capture reached 287.14 FPS on Gen3 ×1.** Its 2,070 pictures took 7.209 seconds against a 6.900 second target. Closing the 309 ms gap requires 4.48% more throughput. This engineering test covers 69.009 seconds of source media and seven seconds of hardware activity. Sustained 300 FPS remains open.

| Workload | Pictures | Source time | Capture FPS | Stream open to close FPS | HEVC Mb/s at playback rate |
|---|---:|---:|---:|---:|---:|
| Earlier 16-segment panel twice | 512 | — | 272.95 | 272.59 | — |
| Blackmagic camera | 135 | 4.5045 s | 281.08 | 279.44 | 30.90 |
| Big Buck Bunny | 900 | 30 s | 283.05 | 282.71 | 28.25 |
| Camera and animation twice in one stream | 2,070 | 69.009 s | 287.14 | 287.01 | — |

## Image quality

| Source | Pictures scored | Mean VMAF v0.6.1 | Mean SSIM (All) |
|---|---:|---:|---:|
| Blackmagic camera | 135 | 95.8077 | 0.967400 |
| Big Buck Bunny | 900 | 95.7794 | 0.981977 |

The reference is a software Lanczos downscale of the native ProRes source. These scores include differences in scaling and encoding. No matched-rate x265 run was performed on these clips. Every decoded I420 frame on the workstation matched the Farm FFmpeg frame hash. The camera score was repeated with explicit 30 Hz frame indexing after the first null mux reported duplicate output timestamps. Both runs produced identical aggregate scores.

## Processing and verification

Farm reads the MOV sample tables and preloads compressed 3840 × 2160 ProRes 422 LT packets. The FPGA decodes ProRes, scales by two in each dimension and encodes 1920 × 1080 HEVC. The host queues packets, reaps returns and checks hashes. The two new clip timers start at the capture loop and stop on the final return, before the final packet hash. Stream wall time includes final checking, opening and closing. File preparation, saving and software decoding are outside both timers. The earlier panel uses the previous verification timer. These are separate tests on the same FPGA image. Different footage and queue behavior limit comparisons between rows.

All 1,035 source packet hashes are distinct. The camera plays at 30000/1001 FPS and animation at 30 FPS. Both first captures passed strict FFmpeg decoding at 1080p. Eight evenly spaced packets per source matched the independent RTL simulation byte for byte. The mixed replay checked all 2,070 outputs against hashes frozen from the first two hardware captures. This proves repeatability over those inputs. Only 16 outputs have an RTL cross-check.

The initial simulation tried obsolete R6 output lengths for both first pictures and failed before hardware testing. The R1737 reference hashes matched both first pictures in the original strict R1761 model. For the other samples a capture-only copy of the testbench reads the actual output size and saves bytes, with the codec RTL unchanged. See `diff` for the two testbench changes. The original strict testbench provides a separate check of continuous replay against those captured packets. No FPGA reconfiguration, reboot or flash writes were needed. The last hardware receipt reports idle with 3,889 accepted and completed, six opens and zero occupancy.

Run `sha256sum -c SHA256SUMS` and `python3 -IB verify.py` from this directory. Raw source files, captures and private Farm receipts stay outside the repository. The SHA-256 digests link the public summaries to the private evidence.

## What limits the mixed run?

The first completion took 15.10 ms. Removing it still yields only 287.61 FPS over the 2,069 remaining completion intervals. The fastest rolling window of 100 intervals reached 297.30 FPS, the slowest 270.89 FPS. Run `python3 -IB timing.py` for the individual files. These are host-observed completions. They include transfer, software polling and the FPGA pipeline. The trace alone cannot separate those costs.

Keep the six-slot stream and test continuous service first. Measure queue starvation, DMA idle cycles, DDR waits and encoder backpressure on the same packet order before choosing an RTL or driver change. A startup-only fix cannot recover 309 ms. Compare the earlier 16-segment panel as well as both new clips on the next image.

[Open the interactive rolling FPS chart](throughput.html) in a browser. Use the slider to inspect a window. Run `python3 -IB plot.py` to regenerate it from the mixed ledger.

## Evidence and limitations

- `verify.py` checks manifest digests, packet sizes, order, sample hashes, cumulative counts and rates. The mixed hashes compare with the first camera and animation runs. `operator.md` records the guard tickets.
- `rtl/` contains strict eight-picture replay logs for each source. The model used the same codec RTL and a modeled bus. Its timing is separate from board throughput.
- `verify_media.py CAPTURE_DIR FFMPEG` checks each saved elementary stream against its packet ledger and reproduces the per-picture Farm decode hashes. `score93.py FFMPEG HEVC MOV FRAME_COUNT` runs in a fresh directory for each source. Pass absolute paths. The analysis aligns by index and scales decoded ProRes to 1080p with Lanczos, accurate rounding, and 8-bit I420. The nominal 30 Hz analysis timebase only pairs frames. Reported bitrates use the actual source frame rates.
- The simulation preparation scripts document the private build workspace. The initial `run.py` references the obsolete R6 anchors. `recheck.py` and `bunny.py` use the strict reference files, and `check.py` pins their corrected hashes. These scripts require the original build and clips. The evidence verifier and rolling chart only need Python and the bundled summaries.
