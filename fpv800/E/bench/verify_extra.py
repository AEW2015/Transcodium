#!/usr/bin/env python3
"""Verify one architecture's extra cadence captures offline, emitting JSON.

Run from fpv800 using the notebook Python. Examples
    python -B E/bench/verify_extra.py -j 2 --expect 81 evidence/boardE-{gop60,gop90,refresh-full,live90}
    python -B E/bench/verify_extra.py -j 2 --expect 33 evidence/boardF-{tuned-full,refresh-full,live90}
    python -B E/bench/verify_extra.py -j 2 --expect 17 evidence/boardJ-{refresh-full,live90}

Accept a whole group, a profile or an individual receipt. Reconstruct the key
schedule independently from the committed native inputs. Both original AV1
decoders must reproduce all recorded 128-bit checks over padded LAST writes.
These fields are checksums. Hardware payloads and raw RAM are not archived.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from review.last import CODECS, EVIDENCE, FF, SHAPES, filehash, require
from B.encode import packet

TRIALS = {
    "boardE-gop60": (60, False, (360, 480)),
    "boardE-gop90": (90, False, (360, 480)),
    "boardE-refresh-full": (90, True, (480,)),
    "boardE-live90": (90, True, (480,)),
    "boardE-retest-live90": (90, True, (480,)),
    "boardE-retest-full": (90, True, (480,)),
    "boardF-tuned-full": (30, False, (480,)),
    "boardF-refresh-full": (90, True, (480,)),
    "boardF-live90": (90, True, (480,)),
    "boardJ-refresh-full": (90, True, (540,)),
    "boardJ-live90": (90, True, (540,)),
    "boardJ-retest-live90": (90, True, (540,)),
    "boardJ-retest-full": (90, True, (540,)),
}
VIDEOS = tuple(f"{n:02}" for n in range(1, 17))
RAW_SIZE = 1920 * 1080 * 3 // 2


def table(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def one(path, **fields):
    matches = [r for r in table(path) if all(r[k] == str(v) for k, v in fields.items())]
    require(len(matches) == 1, f"expected one {fields} row in {path}")
    return matches[0]


def inputs(arg):
    root = Path(arg)
    if not root.is_dir():
        root = EVIDENCE / arg
    root = root.resolve()
    require(root.is_dir(), f"missing input directory {root}")
    group, *parts = root.relative_to(EVIDENCE).parts
    require(group in TRIALS and len(parts) <= 2, f"unsupported trial {arg}")
    arch = group[5]
    names = ("cam",) if group.endswith("-live90") else VIDEOS
    profiles = [f"{arch}-{h}p30" for h in TRIALS[group][2]]
    expected = {EVIDENCE/group/p/s for p in profiles for s in names
                if [p, s][:len(parts)] == parts}
    actual = {p.parent for p in root.rglob("encode.json")}
    require(expected and actual == expected,
            f"receipt inventory mismatch under {arg}, missing {len(expected-actual)}, extra {len(actual-expected)}")
    return arch, sorted(expected)


def sources(arch, policy):
    base = ROOT / arch
    tiler = "E" if arch == "J" else "D"
    hashes = dict(image=filehash(base/"build/route1/routed.bit"),
                  adapter=filehash(base/f"lpc7{arch.lower()}.py"),
                  runner=filehash(base/"build/cadence_capture.py"),
                  transfer=filehash(base/"build/paired_submit.py"),
                  tiler=filehash(ROOT/tiler/"fast/build/tiler.so"),
                  policy_sha256=filehash(Path(policy.__file__)))
    fixture = json.loads((base/"results/cadence-test.json").read_text())
    require(fixture["status"] == "PASS" and fixture["policy"] == hashes["policy_sha256"],
            "policy does not match the submission fixture")
    return hashes


def video(meta, rows, group):
    scene, h, n = meta["scene"], meta["height"], meta["timeline"]
    manifest = one(ROOT/"reports/manifest.csv", id=scene)
    src = Path.home()/"Videos/certuspro-suite/unique/raw"/f"{scene}.i420"
    require(scene in VIDEOS and manifest["video"] == meta["name"] and meta["source"] == str(src),
            "video identity mismatch")
    require(meta["source_frames"] == list(range(n)) and not meta["capture"] and
            all(r["camera_id"] == r["camera_ticks"] == "" for r in rows), "video timeline mismatch")
    if "-gop" in group:
        ref = json.loads((EVIDENCE/"extended"/f"B-{h}p30"/scene/"encode.json").read_text())
        require(n == 90 and meta["start"] == 405 and ref["arch"] == "B" and
                all(ref[k] == meta[k] for k in ("source", "scene", "start", "timeline", "source_frames",
                                               "fps", "height", "width", "native_sha256")),
                "controlled window differs from archived 90-picture input")
    else:
        idx = "E/results/inputs540.csv" if h == 540 else "C/results/inputs.csv"
        record = one(ROOT/idx, scene=scene, height=h)
        require(meta["start"] == 0 and n == int(record["frames"]) == int(manifest["frames"]) and
                record["src_sha256"] == manifest["sha256"] and
                record["native_sha256"] == meta["native_sha256"], "full input manifest mismatch")
    source = ROOT/"work"/f"{scene}-{h}p30-{n}.i420"
    size = meta["width"] * h * 3 // 2
    require(source.stat().st_size == size * n, "native video length mismatch")
    with source.open("rb") as data:
        for _ in range(n):
            yield data.read(size)


def camera(directory, meta, rows):
    # Import only offline converters. Source indices count stored complete
    # pictures, whereas camera IDs include gaps. Skip uncommitted pictures.
    from B.camera_prep import HostArea480, conversion_function
    capture, chosen = meta["capture"], meta["source_frames"]
    raw = capture["raw"]
    source = directory/"live.i420"
    require(meta["scene"] == "cam" and meta["name"] == "CrossLinkU camera" and
            meta["start"] == 0 and meta["source"] == str(source), "camera source mismatch")
    require(len(raw) == capture["frames"] == meta["timeline"] == 960 and
            source.stat().st_size == len(raw) * RAW_SIZE and capture["tiler_sha256"] == meta["tiler"],
            "camera capture count, tiler or archive size mismatch")
    require(chosen == sorted(set(chosen)) and 0 <= chosen[0] <= chosen[-1] < len(raw) and
            len(chosen) + capture["encode_skips"] == len(raw), "camera selection mismatch")
    slots = json.loads((directory/"camera-slots.json").read_text())
    valid = [(r["frame_id"], r["dequeue_ns"]) for r in slots if r.get("frame_id") is not None]
    require(valid == [(r["frame_id"], r["dequeue_ns"]) for r in raw] and
            len(valid) + capture["incomplete_usb_slots"] == len(slots) and
            all(r["hz"] == 72000000 for r in raw), "camera slot log differs from capture")
    if meta["height"] == 480:
        require(capture["resize"] == "AVX2 area" and
                capture["library_sha256"] == filehash(ROOT/"B/build/camera_area.so"),
                "camera area converter mismatch")
        resize = HostArea480()
    else:
        import cv2
        cv2.setNumThreads(1)
        require(capture["resize"] == "OpenCV area", "camera converter mismatch")
        convert = conversion_function()
        def resize(picture):
            return convert(picture, meta["width"], meta["height"])
    with source.open("rb") as data:
        for row, ordinal in zip(rows, chosen):
            frame = raw[ordinal]
            require((int(row["camera_id"]), int(row["camera_ticks"]), int(row["start_ns"])) ==
                    (frame["frame_id"], frame["ticks"], frame["dequeue_ns"]),
                    f"camera metadata mismatch for source picture {ordinal}")
            data.seek(ordinal * RAW_SIZE)
            yield resize(data.read(RAW_SIZE))


@lru_cache(maxsize=16384)
def expected_header(n, w, h, key):
    # A frame OBU with at most 8192 tile bytes has a one- or two-byte LEB.
    # Reconstruct the entire expected header, including render size and Q.
    short = len(packet(b"", w, h, 160, key))
    for length in (short, short+1):
        if 1 <= n-length <= 8192:
            wrapped = packet(bytes(n-length), w, h, 160, key)
            if len(wrapped) == n:
                return wrapped[:length]
    raise ValueError(f"impossible {n}-byte AV1 packet")


def check_scene(directory, legacy, policy, hashes, ff):
    group = directory.parent.parent.name
    arch = group[5]
    period, detect, heights = TRIALS[group]
    code = 9 if arch == "F" else 0
    live = group.endswith("-live90")
    receipt = directory/"encode.json"
    initial = filehash(receipt)
    meta = json.loads(receipt.read_text())
    w, h, scene = meta["width"], meta["height"], meta["scene"]
    require(meta["arch"] == arch and meta["fps"] == 30 and h in heights and w == SHAPES[h] and
            directory.name == scene and directory.parent.name == f"{arch}-{h}p30",
            "receipt architecture, scene, profile or geometry mismatch")
    require(meta["live"] is live and meta["period"] == period and meta["auto_cut"] is detect and
            meta["gain_code"] == code, "cadence or gain metadata mismatch")
    if '-retest-' in group:
        app=ROOT/arch/'build/retest_capture.py'
        replay=json.loads((ROOT/arch/'results/retest-test.json').read_text())
        require(replay['status']=='PASS' and replay['policy']==hashes['policy_sha256']
                and replay['files'][arch+'/build/retest_capture.py']==filehash(app),'isolated repeat harness')
        hashes=dict(hashes,runner=filehash(app))
    for field, digest in hashes.items():
        require(meta[field] == digest, f"{field} digest mismatch")
    trace, stream = directory/"stream.csv", directory/"stream.obu"
    require(filehash(trace) == meta["trace_sha256"], "stream.csv digest mismatch")
    require(filehash(stream) == meta["obu_sha256"], "stream.obu digest mismatch")
    rows = table(trace)
    require(len(rows) == len(meta["source_frames"]) > 0, "frame count mismatch")
    frames = camera(directory, meta, rows) if live else video(meta, rows, group)
    cadence = policy.KeyPolicy(period=period, auto_cut=detect)
    source_id = 17 if live else int(scene)
    native = sha256()
    keys, cuts, checks = [], [], []
    with stream.open("rb") as data:
        for i, (row, picture) in enumerate(zip(rows, frames, strict=True)):
            require(len(picture) == w*h*3//2, f"frame {i} truncated native data")
            native.update(picture)
            key = cadence.select((w, h), picture)
            require(int(row["frame"]) == i and int(row["key"]) == int(key),
                    f"frame {i} order or key mismatch, expected {cadence.reason}")
            profile = (360, 480, 540).index(h) | (int(key) << 5)
            fid = (profile << 56) | (code << 48) | (source_id << 24) | i
            require(int(row["frame_id"]) == fid, f"frame {i} profile, gain, source or index")
            require(int(row["requests"]) == 1 and int(row["q"]) == 160, f"frame {i} requests or Q")
            require(int(row["write_bytes"]) == int(row["read_bytes"]) == 0,
                    f"frame {i} external LAST transfer")
            n = int(row["bytes"])
            require(3 < n <= 8300, f"frame {i} bad packet length")
            payload = data.read(n)
            require(len(payload) == n and payload[:3] == (b"\x12\0\x0a" if key else b"\x12\0\x32") and
                    payload.startswith(expected_header(n, w, h, key)), f"frame {i} OBU boundary or header")
            value = row["last_check128"]
            require(re.fullmatch("[0-9a-f]{32}", value or ""), f"frame {i} invalid LAST check")
            checks.append(value)
            if key:
                keys.append(i)
            if cadence.reason == "cut":
                cuts.append(i)
            cadence.accept((w, h), key)
        require(not data.read(1), "extra packet bytes")
    require(native.hexdigest() == meta["native_sha256"], "committed native picture hash mismatch")
    require(keys == meta["keys"] and keys[0] == 0, "receipt key list mismatch")
    if not detect:
        require(keys == list(range(0, len(rows), period)), "unexpected periodic cadence")
    output = legacy.validate(stream, w, h, checks, CODECS, ff)
    require(output["obu_sha256"] == meta["obu_sha256"] and filehash(trace) == meta["trace_sha256"] and
            filehash(receipt) == initial, "receipt changed while decoding")
    output.update(keys=len(keys), key_frames=keys, cuts=cuts, period=period, auto_cut=detect,
                  gain_code=code, native_sha256=native.hexdigest(), trace_sha256=meta["trace_sha256"],
                  encode_sha256=initial, timeline=meta["timeline"], skipped=meta["timeline"] - len(rows))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("groups", nargs="+")
    parser.add_argument("-j", "--jobs", type=int, default=2)
    parser.add_argument("--ffmpeg", type=Path, default=FF)
    parser.add_argument("--expect", type=int, help="required number of unique scene receipts")
    args = parser.parse_args()
    if not args.ffmpeg.is_file() or args.jobs < 1:
        parser.error("Use the camera notebook Python or pass --ffmpeg PATH and a positive -j")
    start = time.monotonic()
    issues = {}
    report = dict(check_sha256=filehash(Path(__file__)), ffmpeg_sha256=filehash(args.ffmpeg),
                  repack_sha256=filehash(ROOT/"review/last.py"), packet_sha256=filehash(ROOT/"B/encode.py"),
                  decoders=CODECS, groups={}, issues=issues)
    seen = set()
    try:
        planned = [inputs(arg) for arg in args.groups]
        arch, = {a for a, _ in planned}
        legacy = import_module(f"{arch}.verify.check_last")
        policy = import_module("J.build.cadence_policy" if arch == "J" else f"{arch}.bench.key_policy")
        hashes = sources(arch, policy)
        require(CODECS == legacy.CODECS == ("libdav1d", "libaom-av1"), "both decoders required")
        report.update(arch=arch, provenance=hashes, base_check_sha256=filehash(Path(legacy.__file__)),
                      lib_sha256=filehash(legacy.LIB) if legacy.FAST else None)

        def run(directory):
            try:
                return check_scene(directory, legacy, policy, hashes, args.ffmpeg)
            except Exception as exc:
                return f"{type(exc).__name__}: {exc}"

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for group, (_, dirs) in zip(args.groups, planned):
                unique = {p.resolve() for p in dirs}
                require(len(unique) == len(dirs) and not seen & unique, "duplicate receipt directory")
                seen.update(unique)
                totals = Counter()
                reports = {}
                for directory, result in zip(dirs, pool.map(run, dirs)):
                    label = directory.parent.name + "/" + directory.name
                    if isinstance(result, str):
                        issues[group+"/"+label] = result
                    else:
                        reports[label] = result
                        totals.update({k: result[k] for k in ("pictures", "keys", "last_bytes")})
                report["groups"][group] = dict(scenes=len(dirs), passed=len(reports), **totals, reports=reports)
        require(sources(arch, policy) == hashes, "capture sources changed while verifying")
    except Exception as exc:
        issues["inputs"] = f"{type(exc).__name__}: {exc}"
    if args.expect is not None and len(seen) != args.expect:
        issues["total"] = f"expected {args.expect} scenes, found {len(seen)}"
    report.update(status="FAIL_OR_INCOMPLETE" if issues else "PASS", wall_s=round(time.monotonic()-start, 3))
    print(json.dumps(report, indent=2))
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
