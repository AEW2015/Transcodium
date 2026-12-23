# Paired vision scoring

Run from the `fpv800` directory. The local camera kernel has OpenCV and NumPy.

```bash
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
"$PY" -B vision/check.py
"$PY" -B vision/score.py source.i420 output.i420 --frames 0,15 --steps 1
```

Pass planar 8-bit I420 at 1920×1080 with matched frame times. Compare the original master to a reconstruction cropped to visible dimensions and expanded to the master grid on the host. For a deadline run, first reconstruct the display timeline with held frames. Record that timeline, source start, sample indices and tracking window length with the results. For a shorter reconstruction use `--ref-start N` to identify the source frame represented by output index zero. Sampling indices refer to the output. Each index selects a single object and text sample, plus a tracking window from that tick to the tick `--steps` later. The default samples one central adjacent pair. Use `--steps 10` for the project's 11-picture tracking protocol and `--steps 0` to omit tracking. A single-picture pair omits tracking by default.

Programmatic use accepts paths, bytes and contiguous uint8 I420 arrays. Use separate processes for concurrent calls because OpenCV's network state is shared inside each process. Source predictions are cached by frame content with a bounded 1,024-entry cache. Each call returns counts and fractions. Use `summarize` to pool counts before dividing, and keep null rates when no eligible targets exist.

```python
from vision.score import score, summarize
results = [score(source, output, frames=[0], steps=1, psm=6 if scene == "16" else 11)
           for scene, source, output in pairs]
totals = summarize(results)
```

## Interpretation

These are sampled agreement metrics against the source's own predictions. None establishes ground-truth accuracy, human readability or piloting safety. The algorithms follow the local Transcodium ladder's `task_metrics/{track,objects,ocr_scene16}.py`. This scorer supports varying clip lengths, camera imagery and all 80 detector classes. Historical task totals used selected scene classes and specific sampling windows. Compare only scores with matching protocols.

- **Tracking** measures joint redetection and tracking. Select up to 200 Shi–Tomasi corners on the starting luma frame with quality 0.01, spacing 20 px and block size 7. Follow them with pyramidal Lucas–Kanade, a 21×21 window, levels 0–3 and round-trip error at most 1.5 px per step. The denominator counts source paths that survive the window. Independently detected reconstructed corners must start and remain within 4 px of the source path at every tick and pass the same forward/backward test. A one-step test measures short-term retention only.
- **Object recall and precision** use OpenCV Zoo YOLOX 2022nov FP32 on the same 1080p I420-to-BGR conversion for both sides. Resize to 640×360, align to the top of a 640×640 RGB canvas filled with 114, use a score threshold of 0.25 and class-aware nonmaximum suppression at IoU 0.50. Maximize the number of one-to-one, same-class box matches at IoU ≥0.50. Recall divides matches by source detections. Precision divides by reconstructed detections.
- **Text recall** uses Tesseract 5.5.0 English. Convert limited-range Y to full range, use sparse text mode 11 by default or `--psm 6` for the AV1 Article page. Casefold and retain alphanumeric characters only. Reference words need confidence ≥80 and at least two normalized characters. Match boxes one-to-one by descending IoU ≥0.30 before counting exact string matches. Report exact matches divided by eligible source words. Frames with no such words contribute no targets. Spurious source OCR can occur on textures and HUD graphics, so report Article separately when making a readability claim.

## Checks and local model paths

`check.json` records a run of `check.py` against the continuous suite. It reproduced source track counts for frames 15–25 in all 16 scenes. The original class subsets on frame 15 matched all 50 archived reference boxes for scenes 09, 10 and 12. On Article frame 45, all 512 high-confidence words matched the identity control. Blank output preserved zero of those words and zero of 25 detected objects on Race Crowd frame 45. Missing-target, invalid-offset and pooled-count tests also passed.

On this host, single-process identity checks with a loaded detector and fresh input took about 0.65 s for the Race Crowd pair and 1.25 s for the Article pair. Reusing identical inputs took 0.05–0.06 s. These timings measure offline scoring only. A changed output incurs new inference. Scoring time is excluded from codec latency.

`FPV_YOLOX` may override the default ONNX file at `~/.cache/task-metrics-models/object_detection_yolox_2022nov.onnx`. `FPV_TESS` may override the Tesseract prefix at `~/.cache/task-metrics-ocr/root/usr`. The scorer validates both the ONNX file and English trained data against the pinned hashes in `check.json`. No network or device access is needed.
