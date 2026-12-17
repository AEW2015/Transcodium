# Drone playback on SCU200 · AV1 and AV2

RTL simulation of the cam8 detail encoders with a simulated DDR source. Each row covers 120 frames at 1080p30. Slower and faster refer to image motion within the same flight.

| Scene | Flow px/frame | Codec | Mean Mb/s | Peak 1 s Mb/s | Mean VMAF | Min VMAF | Frames > 90 | Keys |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| Rockies slower | 4.23 | AV1 | 31.16 | 31.93 | 69.48 | 55.81 | 0/120 | 120 |
| Rockies slower | 4.23 | AV2 | 34.98 | 36.24 | 37.23 | 0.00 | 0/120 | 60 |
| Rockies faster | 15.20 | AV1 | 36.76 | 37.91 | 93.18 | 63.14 | 104/120 | 120 |
| Rockies faster | 15.20 | AV2 | 41.95 | 43.69 | 55.98 | 0.00 | 60/120 | 60 |
| Coast slower | 5.60 | AV1 | 7.85 | 9.39 | 84.39 | 80.52 | 3/120 | 48 |
| Coast slower | 5.60 | AV2 | 9.67 | 11.10 | 74.93 | 47.27 | 0/120 | 46 |
| Coast faster | 13.50 | AV1 | 11.01 | 12.32 | 90.26 | 79.54 | 71/120 | 82 |
| Coast faster | 13.50 | AV2 | 11.71 | 13.52 | 75.23 | 33.15 | 39/120 | 50 |
| Calvillo drift | 0.33 | AV1 | 26.28 | 26.39 | 75.57 | 71.76 | 0/120 | 120 |
| Calvillo drift | 0.33 | AV2 | 24.12 | 24.27 | 37.83 | 0.00 | 0/120 | 60 |

## Quality by frame type

| Scene | Codec | Key VMAF | Inter VMAF |
|---|---|---:|---:|
| Rockies slower | AV1 | 69.48 | — |
| Rockies slower | AV2 | 0.00 | 74.45 |
| Rockies faster | AV1 | 93.18 | — |
| Rockies faster | AV2 | 12.95 | 99.01 |
| Coast slower | AV1 | 84.04 | 84.62 |
| Coast slower | AV2 | 65.35 | 80.88 |
| Coast faster | AV1 | 90.08 | 90.65 |
| Coast faster | AV2 | 55.36 | 89.42 |
| Calvillo drift | AV1 | 75.57 | — |
| Calvillo drift | AV2 | 0.00 | 75.65 |

Rates include native packet headers. The peak is the largest sliding sum of 30 frames. Scores use the 1920 × 1080 visible area and vmaf_v0.6.1. The two encoders ran at their current settings. Bitrate and quality can both change.

## Simulated latency in milliseconds

All times start at the playback request. First and last refer to accepted entropy bytes. Payload marks the first accepted 64-bit word for this codec on CPR8. The formatter waits for a 128-byte record or the end of the tile. Pair ends at the accepted CPR8 footer and includes both streams and raw video. The 187.5 MHz model includes a 0.087 ms prefill and randomized read stalls. It excludes upload, camera, PCIe, software and display.

| Scene | Codec | First range | Payload range | Last range | Last p95 | Pair max | Input pause max |
|---|---|---:|---:|---:|---:|---:|---:|
| Rockies slower | AV1 | 0.316–0.316 | 0.554–0.776 | 19.02–21.48 | 21.13 | 21.48 | 4.36 |
| Rockies slower | AV2 | 0.316–0.316 | 0.549–1.006 | 18.62–20.89 | 20.67 | 21.48 | 4.36 |
| Rockies faster | AV1 | 0.316–0.317 | 0.554–1.021 | 23.37–27.08 | 26.62 | 27.08 | 9.83 |
| Rockies faster | AV2 | 0.316–0.547 | 0.548–1.032 | 22.98–26.40 | 26.05 | 27.08 | 9.83 |
| Coast slower | AV1 | 0.316–0.546 | 1.079–5.966 | 15.98–16.61 | 16.39 | 16.61 | 0.06 |
| Coast slower | AV2 | 0.316–1.057 | 1.047–12.170 | 15.85–16.21 | 16.13 | 16.61 | 0.06 |
| Coast faster | AV1 | 0.316–0.546 | 1.093–4.043 | 15.99–16.46 | 16.35 | 16.46 | 0.19 |
| Coast faster | AV2 | 0.316–1.057 | 1.046–12.021 | 15.85–16.18 | 16.08 | 16.46 | 0.19 |
| Calvillo drift | AV1 | 0.316–0.316 | 1.029–1.030 | 20.12–20.48 | 20.43 | 20.48 | 3.53 |
| Calvillo drift | AV2 | 0.316–1.057 | 1.020–6.711 | 19.65–19.99 | 19.97 | 20.48 | 3.53 |

All 600 pairs met the modeled 33.33 ms deadline. The tightest margin was 6.25 ms. The DDR source can pause on backpressure. A live sensor can overflow under the same load.

## Faster versus slower sections

- Rockies AV1 averaged +18.0% in bitrate and +23.70 VMAF points in the faster window.
- Rockies AV2 averaged +19.9% in bitrate and +18.75 VMAF points in the faster window.
- Washington coast AV1 averaged +40.3% in bitrate and +5.87 VMAF points in the faster window.
- Washington coast AV2 averaged +21.1% in bitrate and +0.30 VMAF points in the faster window.

Each comparison samples two four-second windows. Texture, contrast and camera movement vary together. Each coastal window has 24 near-duplicate frame pairs after 23.976 to 30 fps resampling. The Rockies and town windows have none.

See [the method and sources](README.md), [scene totals](summary.csv) and [frame data](frames.csv).

Verilator executable SHA-256 `83272c97cab733c6075fd0fc05cc5f46831c1c5fd08e8aa1c91adc5958c9f335`.

Fast Rockies uses two overlapping simulation runs. Both codecs matched on frames 100–104. The streams were joined at the dual keyframe at index 104 before continuous decoding. See [recovery details](README.md#recovery-of-the-recorded-run).
