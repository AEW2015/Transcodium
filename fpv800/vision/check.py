#!/usr/bin/env python3
"""Identity, degradation, and frozen source checks for sampled task metrics."""
import csv
import hashlib
import json
import platform
import sys
import time
from pathlib import Path

import cv2 as cv
import numpy as np
import score

SUITE = Path.home() / "Videos/certuspro-suite/unique"
FROZEN = SUITE / "evidence/task-metrics-r5g"


def read(scene):
    return score.i420(SUITE / "raw" / f"{scene}.i420")


def timing(method, *args, **kwargs):
    start = time.perf_counter()
    result = method(*args, **kwargs)
    return dict(seconds=round(time.perf_counter()-start, 5), **result)


def main():
    control = {}
    refs = {}
    for line in (FROZEN/"objects/detections.jsonl").read_text().splitlines():
        r = json.loads(line)
        refs[r["scene"], r["frame"]] = r["frames"]["ref"]
    classes = {"09": {14: "bird"}, "10": {0: "person"},
               "12": {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}}
    control["object_check"] = {}
    for scene, labels in classes.items():
        raw = read(scene)[15]
        target = refs[scene, 15]
        assert hashlib.sha256(cv.cvtColor(raw, cv.COLOR_YUV2BGR_I420)).hexdigest() == target["bgr_sha256"]
        filtered = [dict(label=labels[l], xyxy=list(b)) for l, b in score.predict(raw) if l in labels]
        expected = [dict(label=r["label"], xyxy=r["xyxy"]) for r in target["predictions"]]
        assert filtered == expected, (scene, filtered, expected)
        control["object_check"][scene] = len(filtered)
    control["tracking_check"] = {}
    for scene in (f"{i:02}" for i in range(1, 17)):
        raw = read(scene)
        with (FROZEN/"tracking"/f"{scene}.csv").open() as f:
            first = next(csv.DictReader(f))
        start = int(first["start"])
        stats = score.score(raw, raw, [start], steps=10, objects=False, ocr=False)
        assert int(first["reference_tracks"]) == stats["track_match"] == stats["track_ref"]
        control["tracking_check"][scene] = stats["track_ref"]
    # Article text and race-crowd detections are positive controls. A neutral
    # blank frame must preserve neither these targets nor the corners.
    blank = np.full((2, 1620, 1920), 128, np.uint8)
    blank[:, :1080] = 16
    for scene in ("10", "16"):
        raw = read(scene)
        args = dict(ref_start=45, psm=6 if scene == "16" else 11)
        identity = timing(score.score, raw, raw[45:47].tobytes(), **args)
        degraded = timing(score.score, raw, blank, **args)
        repeat = timing(score.score, raw, raw[45:47], **args)
        assert identity["tracking"] == 1 and degraded["tracking"] == 0
        if scene == "10":
            assert identity["object_recall"] == identity["object_precision"] == 1
            assert degraded["object_recall"] == 0 and degraded["object_precision"] is None
        else:
            with (FROZEN/"ocr/frames.csv").open() as f:
                text = next(r for r in csv.DictReader(f) if r["frame"] == "45" and r["lane"] == "identity")
            assert identity["word_match"] == identity["word_ref"] == int(text["ref_words"])
            assert degraded["word_ref"] == identity["word_ref"] and degraded["word_match"] == 0
        assert all(identity[k] == repeat[k] for k in identity if k != "seconds")
        control[scene] = dict(identity=identity, blank=degraded, cached_identity=repeat)
    missing = score.score(blank, blank)
    assert all(missing[k] is None for k in ("tracking", "object_recall", "object_precision", "text_recall"))
    assert score.score(blank[0], blank[0])["track_windows"] == 0
    for args in [dict(frames=[1]), dict(ref_start=1), dict(steps=-1), dict(frames=[0, 0])]:
        try:
            score.score(blank, blank, **args)
        except ValueError:
            pass
        else:
            raise AssertionError(args)
    pooled = score.summarize([control["10"]["identity"], control["10"]["blank"], missing])
    assert pooled["object_recall"] == .5 and pooled["tracking"] == .5
    print(json.dumps(dict(interpreter=sys.executable, python=platform.python_version(), opencv=cv.__version__,
                          numpy=np.__version__, yolox_sha256=score.MODEL_SHA, english_sha256=score.ENGLISH_SHA,
                          scorer_sha256=hashlib.sha256(Path(score.__file__).read_bytes()).hexdigest(),
                          checks=control), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
