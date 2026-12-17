# Drone experiment · bitrate and VMAF

Each cell lists **Mb/s / mean VMAF**. The first 30 frames of each flight window were decoded and scored as a one-second sequence, with the same starting keyframe boundary and the same reference pixels for each test. All values come from RTL simulation.

| Scene | AV1 detail | AV1 cutoff 96 | AV2 detail | AV2 Q128 frozen | AV2 Q128 adaptive | Δ rate vs AV2 detail | Δ VMAF |
|---|---:|---:|---:|---:|---:|---:|---:|
| Rockies slower | 30.89 / 70.52 | 29.62 / 69.77 | 34.94 / 37.68 | 36.32 / 76.93 | 24.37 / 76.93 | -30.3% | +39.25 |
| Rockies faster | 37.91 / 90.00 | 37.23 / 89.78 | 43.69 / 54.79 | 49.17 / 97.58 | 32.41 / 97.58 | -25.8% | +42.80 |
| Coast slower | 9.39 / 85.96 | 8.82 / 84.61 | 11.10 / 70.19 | 7.69 / 83.21 | 5.65 / 83.21 | -49.1% | +13.02 |
| Coast faster | 12.32 / 92.66 | 11.55 / 91.38 | 13.52 / 70.87 | 10.35 / 89.42 | 7.87 / 89.42 | -41.8% | +18.55 |
| Calvillo drift | 26.39 / 74.97 | 24.37 / 74.14 | 24.27 / 37.46 | 25.89 / 74.95 | 18.47 / 74.95 | -23.9% | +37.48 |

Across these equal-duration excerpts, AV2 changed from 25.51 to 17.75 Mb/s (-30.4%) and from 54.20 to 84.42 mean VMAF. 1 of five scene means exceeded 90. 47 of 150 individual frames exceeded 90.

## What changed

- The AV1 test drops keyframe AC coefficients with magnitude below 96 before quantization. The production inter policy is unchanged.
- AV2 uses Q128 on keys and inter frames. If an anchor needs more than the available 32 KiB of extra coefficients, the encoder finishes the key at full selected precision and forces another key. It cannot predict from a partially saved picture.
- Adaptive entropy coding reduced mean rate by 31.4% relative to frozen Q128. The decoded image hashes and keyframe schedules matched for all 150 frames.

## Choosing the key quantizer

The additional Q104 adaptive test changes the key quantizer and retains Q128 inter frames. All five windows were tested with both settings. Each row lists Mb/s / mean VMAF.

| Scene | Q128 adaptive | Q104 adaptive | Q128 keys | Q104 keys |
|---|---:|---:|---:|---:|
| Rockies slower | 24.37 / 76.93 | 35.28 / 83.17 | 30 | 30 |
| Rockies faster | 32.41 / 97.58 | 43.93 / 99.12 | 30 | 30 |
| Coast slower | 5.65 / 83.21 | 10.42 / 91.46 | 13 | 28 |
| Coast faster | 7.87 / 89.42 | 12.11 / 95.64 | 14 | 30 |
| Calvillo drift | 18.47 / 74.95 | 27.73 / 79.59 | 30 | 30 |

An excerpt with 30 keys had no inter frames. Those scenes test spatial coding and the reference capacity limit. They do not demonstrate efficient motion compensation.

## Averages over the five one-second excerpts

| Configuration | Native Mb/s | Mean VMAF | Scenes above 90 | Frames above 90 | Largest packet in bytes |
|---|---:|---:|---:|---:|---:|
| AV1 detail | 23.38 | 82.82 | 2/5 | 40/150 | 159,734 |
| AV1 cutoff 96 | 22.32 | 81.94 | 1/5 | 38/150 | 157,107 |
| AV2 detail | 25.51 | 54.20 | 0/5 | 25/150 | 219,459 |
| AV2 Q128 adaptive | 17.75 | 84.42 | 1/5 | 47/150 | 146,044 |
| AV2 Q104 adaptive | 25.90 | 89.80 | 3/5 | 65/150 | 190,161 |

Q128 favors lower rate. Q104 trades more bits for higher quality. The AV1 cutoff reduced its mean rate slightly and reduced its mean VMAF. Keep the existing AV1 setting for the reference comparison.

These are short in-sample comparisons. The Q128 selection used the first six frames of the same windows. No rate matching or generalization to other flights is implied. Inspect the key counts, single-picture peaks, minimum scores and individual traces before using a preset.

[30-frame comparisons](drone30.csv) · [Q128 traces](drone-frames.csv) · [Q104 traces](quality-frames.csv) · [Six-frame search](sweep6.csv) · [Capacity experiment](spill.csv) · [Full 120-frame detail baselines](RESULTS.md) · [Reproduce](README.md)
