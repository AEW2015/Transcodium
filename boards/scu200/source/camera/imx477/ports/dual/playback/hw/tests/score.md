# Continuous scoring checks

Run from `ports/dual/playback` with the camera Python environment, FFmpeg with libdav1d, the same VMAF CLI as the baseline and the checksum-pinned AVM v1.0.0 build. The comparison test reads `build/ddr-playback/adapt30/q128/{town,coast-fast}` and the source WebM cache under the camera tree. It leaves those recordings unchanged.

```sh
python3 hw/tests/score_check.py -v
python3 hw/score.py "$CAPTURE_DIR"
```

The second command accepts a `record.py` directory containing `capture.json`, `AV01.ivf` and `AV02.ivf`. Use `--directory PATH` for an alternate source cache. Python callers can use `score(folder, directory=media.SOURCE)`. A recording starts at frame zero and may cover a prefix or an entire clip. Only the test harness applies the older simulations' offsets.

The scorer checks IVF headers, timestamps, keyframe flags, payload lengths and SHA-256 hashes. It rebuilds each padded I420 picture from the recorded scene and checks both raw hashes before cropping each plane to the visible 1920 × 1080 area. AV1 uses libdav1d with an explicit top-left crop. AV2 uses the reference decoder's display window. Separate pipes feed both continuous VMAF runs from one reference pass. Decoder output sizes, frame numbering, EOF, process status and score counts must match. Pixel buffers stay bounded. Only the small timing, hash and score records grow with frame count.

On success `results.json` contains the rates, quality and matched comparison. `AV01/scores.json` and `AV02/scores.json` retain every metric. Native Mb/s uses packet bytes × 8 × 30 / frames / 1,000,000, excluding IVF framing. P05 uses nearest rank. The count above 90 is strict. Scoring runs after capture and does not contribute to the device timing fields. Check the exit status before using reports from a repeated run.

## Regression results on 2026-12-16

| Prior RTL capture | Pictures | AV1 mean VMAF | AV2 mean VMAF |
| --- | ---: | ---: | ---: |
| town | 30 | 74.139134 | 74.945822 |
| coast-fast | 30 | 91.380644 | 89.419680 |

All 120 per-frame metric records, reference and decoded hashes, native rates and summary scores matched the original file-based runs exactly with VMAF 17a67b2 and model vmaf_v0.6.1. The coast test contains both keyframes and inter frames. The suite also rejected a misaligned source and an incorrect packet hash. These figures verify scorer equivalence on existing simulation data and do not establish hardware quality.
