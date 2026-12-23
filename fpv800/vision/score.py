#!/usr/bin/env python3
"""Sample paired 1080p30 I420 streams for FPV vision task retention.

The source supplies proxy labels. No label is derived from the reconstructed
video. This module follows the CertusPro ladder task_metrics/ conventions
while accepting arbitrary short clips and camera pairs. All COCO classes
are tested. Use separate processes for parallel scoring.
"""
import argparse
from collections import Counter, OrderedDict
import csv
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess

import cv2 as cv
import numpy as np

cv.setNumThreads(1)
cv.ocl.setUseOpenCL(False)
W, H = 1920, 1080
SIZE = W * H * 3 // 2
MODEL = Path(os.environ.get("FPV_YOLOX", Path.home()/".cache/task-metrics-models/object_detection_yolox_2022nov.onnx"))
TESS = Path(os.environ.get("FPV_TESS", Path.home()/".cache/task-metrics-ocr/root/usr"))
MODEL_SHA = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
ENGLISH_SHA = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
LK = dict(winSize=(21, 21), maxLevel=3,
          criteria=(cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 30, .01))
_COUNTS = ("track_ref", "track_match", "track_found", "object_ref", "object_pred", "object_match",
           "word_ref", "word_match", "track_windows", "object_frames", "ocr_frames")
_memo = OrderedDict()


def cached(key, compute):
    # Cache only predictions, never retain the images or their mappings.
    if key not in _memo:
        _memo[key] = compute()
        if len(_memo) > 1024:
            _memo.popitem(last=False)
    _memo.move_to_end(key)
    return _memo[key]


def verify(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected model checksum for {path}")


def i420(data):
    if isinstance(data, (str, os.PathLike)):
        data = np.memmap(data, mode="r", dtype=np.uint8)
    elif isinstance(data, (bytes, memoryview, bytearray)):
        data = np.frombuffer(data, np.uint8)
    else:
        data = np.asarray(data)
    if data.dtype != np.uint8 or not data.size or data.size % SIZE:
        raise ValueError("Expected whole 1920x1080 planar I420 byte frames")
    return data.reshape(-1, H*3//2, W)


def corners(img):
    xy = cv.goodFeaturesToTrack(img, maxCorners=200, qualityLevel=.01, minDistance=20, blockSize=7)
    return np.empty((0, 2), np.float32) if xy is None else xy.reshape(-1, 2)


def distance(a, b):
    return np.linalg.norm(a-b, axis=-1)


def follow(seq, xy):
    """Return the initial points and all forward/backward-consistent paths."""
    good = np.ones(len(xy), dtype=bool)
    path = [xy]
    for a, b in zip(seq, seq[1:]):
        if not good.any():
            return np.empty((0, len(seq), 2), np.float32)
        q, ok, _ = cv.calcOpticalFlowPyrLK(a, b, path[-1], None, **LK)
        good &= ok.ravel().astype(bool) & np.isfinite(q).all(1)
        good &= (q[:, 0] >= 0) & (q[:, 0] < W) & (q[:, 1] >= 0) & (q[:, 1] < H)
        q[~good] = path[-1][~good]
        back, ok, _ = cv.calcOpticalFlowPyrLK(b, a, q, None, **LK)
        good &= ok.ravel().astype(bool) & (distance(path[-1], back) <= 1.5)
        path.append(q)
    return np.stack(path, axis=1)[good]


def tracks(src, out):
    key = ("tracks", *(hashlib.sha256(frame).digest() for frame in src))
    ref = cached(key, lambda: follow(src, corners(src[0])))
    pts = corners(out[0])
    # Both point lists have minimum spacing 20 px. A 4 px match is unique.
    a, b = np.where(distance(ref[:, None, 0], pts[None, :]) <= 4)
    # Preserve correspondence when invalid tracks disappear. Compare each
    # successfully tracked initial position with its own source trajectory.
    trajectories = follow(out, pts[b])
    _, index = np.where(distance(trajectories[:, None, 0], pts[b][None, :]) <= .01)
    kept = distance(trajectories, ref[a[index]]).max(axis=1) <= 4
    return dict(track_ref=len(ref), track_found=len(a), track_match=int(kept.sum()), track_windows=1)


@lru_cache(maxsize=1)
def detector():
    verify(MODEL, MODEL_SHA)
    net = cv.dnn.readNetFromONNX(str(MODEL))
    net.setPreferableBackend(cv.dnn.DNN_BACKEND_OPENCV)
    grids, scales = [], []
    for stride in (8, 16, 32):
        coords = np.arange(640//stride, dtype=np.float32)
        x, y = np.meshgrid(coords, coords)
        grids.append(np.column_stack((x.ravel(), y.ravel())))
        scales.append(np.full((x.size, 1), stride, np.float32))
    return net, np.concatenate(grids), np.concatenate(scales)


def predict(im):
    net, grid, stride = detector()
    canvas = np.full((640, 640, 3), 114, np.uint8)
    canvas[:360] = cv.resize(cv.cvtColor(im, cv.COLOR_YUV2BGR_I420), (640, 360))
    net.setInput(cv.dnn.blobFromImage(canvas, swapRB=True))
    pred = net.forward()[0]
    if pred.shape != (8400, 85) or not np.isfinite(pred).all():
        raise ValueError("Invalid YOLOX output")
    labels = pred[:, 5:].argmax(axis=1)
    conf = pred[:, 4] * pred[np.arange(len(pred)), 5+labels]
    valid = conf >= .25
    if not valid.any():
        return []
    xy = (pred[valid, :2] + grid[valid]) * stride[valid]
    wh = np.exp(pred[valid, 2:4]) * stride[valid]
    boxes = np.column_stack((xy-wh/2, wh))
    ids = labels[valid]
    selected = cv.dnn.NMSBoxesBatched(boxes.tolist(), conf[valid].tolist(), ids.tolist(), .25, .50)
    found = []
    for idx in selected:
        x, y, w, h = boxes[idx].astype(float) * 3
        box = (max(x, 0), max(y, 0), min(x+w, W), min(y+h, H))
        if box[2] > box[0] and box[3] > box[1]:
            found.append((int(ids[idx]), box))
    return found


def iou(a, b):
    x = max(0, min(a[2], b[2])-max(a[0], b[0]))
    y = max(0, min(a[3], b[3])-max(a[1], b[1]))
    if x*y == 0:
        return 0.
    return x*y / ((a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - x*y)


def objects_matched(ref, out):
    """Maximum cardinality one-to-one matches with class and IoU gates."""
    edges = []
    for label, box in ref:
        choices = [(iou(box, b), j) for j, (l, b) in enumerate(out) if l == label]
        edges.append([j for v, j in sorted(choices, reverse=True) if v >= .5])
    assigned = {}

    def assign(i, seen):
        for j in edges[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in assigned or assign(assigned[j], seen):
                assigned[j] = i
                return True
        return False

    for i in sorted(range(len(ref)), key=lambda k: len(edges[k])):
        assign(i, set())
    return len(assigned)


@lru_cache(maxsize=1)
def tessenv():
    trained = TESS/"share/tesseract-ocr/5/tessdata"
    verify(trained/"eng.traineddata", ENGLISH_SHA)
    return dict(os.environ, TESSDATA_PREFIX=str(trained),
                LD_LIBRARY_PATH=str(TESS/"lib/x86_64-linux-gnu"), OMP_THREAD_LIMIT="1")


LUMA = np.clip(np.rint((np.arange(256, dtype=np.float32)-16)*255/219), 0, 255).astype(np.uint8)


def recognize(y, psm):
    # Lossless PGM avoids the time cost of compressing the frame for OCR.
    pgm = b"P5\n1920 1080\n255\n" + cv.LUT(y, LUMA).tobytes()
    cmd = [str(TESS/"bin/tesseract"), "stdin", "stdout", "-l", "eng", "--psm", str(psm), "tsv"]
    r = subprocess.run(cmd, env=tessenv(), input=pgm, capture_output=True, check=True, timeout=60)
    result = []
    for row in csv.DictReader(io.StringIO(r.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        token = "".join(c for c in row["text"].casefold() if c.isalnum())
        if token and float(row["conf"]) >= 0:
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            result.append((token, (x, y, x+w, y+h), float(row["conf"])))
    return result


def words_matched(ref, out):
    # Match by geometry before testing the string, even for repeated words.
    choices = []
    for i, (_, a, _) in enumerate(ref):
        for j, (_, b, _) in enumerate(out):
            if a[1] < b[3] and a[3] > b[1]:
                v = iou(a, b)
                if v >= .3:
                    choices.append((v, i, j))
    used_ref, used_out = set(), set()
    exact = 0
    for _, i, j in sorted(choices, reverse=True):
        if i not in used_ref and j not in used_out:
            used_ref.add(i)
            used_out.add(j)
            exact += ref[i][0] == out[j][0]
    return exact


def summarize(rows):
    """Pool counts across windows or runs before dividing. Null means no targets."""
    c = {k: sum(item.get(k, 0) for item in rows) for k in _COUNTS}
    for label, n, d in (("tracking", "track_match", "track_ref"),
                        ("object_recall", "object_match", "object_ref"),
                        ("object_precision", "object_match", "object_pred"),
                        ("text_recall", "word_match", "word_ref")):
        c[label] = c[n]/c[d] if c[d] else None
    return c


def score(ref, rec, frames=None, ref_start=0, steps=1, objects=True, ocr=True, psm=11):
    """Score track windows [i,i+steps] and YOLOX/OCR on the first tick of each.

    ref_start is the source frame corresponding to rec[0]. Use steps=0 for
    detector/OCR only. A single-picture pair automatically disables tracking.
    """
    a, b = i420(ref), i420(rec)
    if ref_start < 0 or steps < 0 or ref_start+len(b) > len(a):
        raise ValueError("Check reference offset, reconstruction duration and steps")
    if len(b) == 1 and steps == 1:
        steps = 0
    if frames is None:
        frames = [(len(b)-steps)//2]
    frames = list(frames)
    if not frames or len(frames) != len(set(frames)) or any(i < 0 or i+steps >= len(b) for i in frames):
        raise ValueError("Frame index invalid or window overrun")
    rows = []
    for i in frames:
        j = i+ref_start
        item = {}
        if steps:
            item.update(tracks(a[j:j+steps+1, :H], b[i:i+steps+1, :H]))
        if objects:
            original, decoded = [cached(("obj", hashlib.sha256(yuv).digest()), lambda: predict(yuv))
                                 for yuv in (a[j], b[i])]
            item.update(object_ref=len(original), object_pred=len(decoded),
                        object_match=objects_matched(original, decoded), object_frames=1)
        if ocr:
            def words(y):
                return cached(("text", psm, hashlib.sha256(y).digest()), lambda: recognize(y, psm))
            labels = [r for r in words(a[j, :H]) if r[2] >= 80 and len(r[0]) >= 2]
            matches = words_matched(labels, words(b[i, :H])) if labels else 0
            item.update(word_ref=len(labels), word_match=matches, ocr_frames=1)
        rows.append(item)
    return summarize(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("ref")
    p.add_argument("rec")
    p.add_argument("--frames", help="zero-based starts in reconstruction, comma-separated")
    p.add_argument("--ref-start", type=int, default=0)
    p.add_argument("--steps", type=int, default=1)
    p.add_argument("--no-ocr", action="store_true")
    p.add_argument("--no-objects", action="store_true")
    p.add_argument("--psm", type=int, choices=[6, 11], default=11)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    indices = [int(s) for s in a.frames.split(",")] if a.frames else None
    report = score(a.ref, a.rec, indices, a.ref_start, a.steps, not a.no_objects, not a.no_ocr, a.psm)
    text = json.dumps(report, indent=2, allow_nan=False)
    if a.out:
        a.out.write_text(text+"\n")
    print(text)


if __name__ == "__main__":
    main()
