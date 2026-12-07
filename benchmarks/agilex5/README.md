# Agilex 5 capture fixture

The synthetic input contains 15 progressive 3840×2160 HEVC Main pictures in five closed I/P/P groups with zero motion. The paired 33,602-byte AV1 stream is the first 15 pictures returned by the board in the packed PIO run below. Each expected output picture is 1920×1080 planar 8-bit 4:2:0. [Input](fixtures/spatial-15.hevc) · [Captured output](fixtures/spatial-15.obu) · [Expected lengths and hashes](fixtures/manifest.json)

Run from the repository root. The first command checks the compressed files and individual HEVC access units. The second also checks the decoded UHD input against per-picture CRCs, then checks each HD picture and the whole output stream against SHA-256 with both dav1d and libaom. It requires an FFmpeg build with both AV1 decoders.

```sh
python3 benchmarks/agilex5/verify.py
python3 benchmarks/agilex5/verify.py --ffmpeg ffmpeg
```

To measure source-relative quality for this capture, use an FFmpeg build
with dav1d, libaom and libvmaf.

```sh
python3 benchmarks/agilex5/score_quality.py --output agilex5-quality.json
```

The scorer checks the archived hashes, decodes the output with both AV1
decoders and uses a rounded per-plane 2×2 box filter on the decoded HEVC
source. It reports per-frame and aggregate 1080p PSNR, SSIM and VMAF with
model `vmaf_v0.6.1`, plus the elementary-stream bitrate at assumed
30 FPS playback. This synthetic capture represents one operating point.
[Quality report](../streaming/agilex5-quality.json)

At 537.6 kb/s, pooled PSNR across planes is 21.17 dB. Mean SSIM is 0.907
and mean VMAF is 43.10. The lowest frame scores are 16.31 dB PSNR,
0.720 SSIM and 0.00 VMAF. With 15 frames, the nearest-rank fifth percentile
equals the minimum. Pooled PSNR uses the mean of the frame MSE values.

### Matched-rate AV1 comparison

The [matched comparison](matched-av1-quality.json) starts from the same
independently decoded and scaled 15 reference pictures. The libaom realtime
software control uses CPU setting 6, CRF 47 and a three-picture key interval.
It stays within 3.12% of the board bitstream size. Both AV1 decoders agree
within each output stream. The source-relative quality results apply to this
short synthetic fixture and its declared operating point.

| Output | Bitrate at 30 FPS | Pooled PSNR | Mean SSIM | Mean VMAF |
| --- | ---: | ---: | ---: | ---: |
| Archived Agilex 5 capture | 537.6 kb/s | 21.17 dB | 0.9071 | 43.10 |
| libaom software control | 554.4 kb/s | 47.88 dB | 0.9947 | 96.51 |

The report gives frame-by-frame scores and all rate-search attempts.

```sh
python3 benchmarks/agilex5/compare_av1.py --ffmpeg ffmpeg --output matched-av1-quality.json
```

## Historical board measurements

The Agilex 5 Modular ES lab ran one stream per test on December 4–5, 2026. Each row identifies the lab run and the SHA-256 prefix of its FPGA image.

| Test | Workload and result | Lab run / image |
| --- | --- | --- |
| HEVC → AV1, packed PCIe PIO | 1,200 fixture loops, 18,000 pictures. Steady 30.00 fps at 30 Hz. Nine pictures missed their individual deadline, the worst by 6.390 ms. | `broader-18000` / `e9aa1fb00227` |
| HEVC → AV1, staged PCIe DMA | 40 fixture loops, 600 pictures. Steady 30.00 fps at 30 Hz. All 600 met their deadline. | `board-20261205T2211Z/paced` / `7572df0d5a2a` |
| ProRes 422 Standard → AV1 | Two six-picture 10-bit 4:2:2 segments from the same 4K recorded mixer composite. The outputs contained 11,093 and 11,676 bytes, retained all six timestamps per segment and passed both AV1 decoders. Sustained ProRes frame rate remains unmeasured. | `v4-camera-six-hardware`, `board-20261205T2226Z` / `c8c779ccc76b` |
| Fractional-motion tensor DSP | The board compared three HEVC luma filter phases against expected values. All 2,286 input windows retired in 2,693 cycles with zero mismatches. | `prores-tensor-combined` / `ed3c03fde336` |

The HEVC runs used PCIe Gen3 ×4. Steady rate excludes the first 29 completions. Deadline counts include all pictures and use the next scheduled release as the deadline. The offline fixture check validates picture contents. Repeating the timing measurements requires a board and host.
