#!/usr/bin/env python3
"""Read-only verification of the extra LPDDR4 cadence captures.

Run from fpv800 using the notebook Python and the actual route directory.
    python -B E/bench/verify_lpddr.py --route K/build/route63 --expect 32 boardK-refresh-full
    python -B E/bench/verify_lpddr.py --route H/build/route63 --expect 33 evidence/boardH-{live90,tuned-full,refresh-full}

Group, profile and individual scene paths are accepted. The H and K runs use
different bitstreams and must be checked separately. Match the image, host
code and input identities, replay causal key decisions, verify every LPDDR4
snapshot, and reconstruct the rolling LAST check with both uncropped decoders.
Only the captured checks and counters are available for physical DDR traffic.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from E.bench import verify_extra as replay
from review.last import CODECS, EVIDENCE, FF, SHAPES, filehash, require

# period, scene detection, gain code, valid native heights
TRIALS = {
    "boardH-live90": (90, True, 9, (480,)),
    "boardH-refresh-full": (90, True, 9, (480,)),
    "boardH-tuned-full": (30, False, 9, (480,)),
    "boardK-refresh-full": (90, True, 0, (480, 540)),
}
MASK = (1 << 32) - 1


def inputs(arg):
    root = Path(arg)
    if not root.is_dir():
        root = EVIDENCE / root
    root = root.resolve(strict=True)
    group, *parts = root.relative_to(EVIDENCE).parts
    require(root.is_dir() and group in TRIALS and len(parts) <= 2, f"unsupported trial {arg}")
    arch = group[5]
    names = ("cam",) if group.endswith("-live90") else replay.VIDEOS
    profiles = [f"{arch}-{h}p30" for h in TRIALS[group][3]]
    expected = {EVIDENCE/group/p/s for p in profiles for s in names if [p, s][:len(parts)] == parts}
    actual = {p.parent for p in root.rglob("encode.json")}
    require(expected and actual == expected and all(p.resolve() == p for p in expected),
            f"receipt inventory mismatch under {arg}, missing {len(expected-actual)}, extra {len(actual-expected)}")
    return arch, sorted(expected)


def sources(arch, policy, route):
    base = ROOT / arch
    require(route.parent == base/"build" and re.fullmatch(r"route[0-9]+", route.name),
            f"expected a {arch}/build/route<number> directory")
    image = route/"routed.bit"
    require(image.is_file() and image.resolve() == image and image.stat().st_size, "missing route bitstream")
    tiler = "D" if arch == "H" else "E"
    host = dict(adapter=base/f"lpc7{arch.lower()}.py", runner=base/"build/cadence_capture.py",
                transfer=base/"build/paired_submit.py", tiler=ROOT/tiler/"fast/build/tiler.so")
    hashes = {k:filehash(p) for k,p in host.items()}
    fixture = json.loads((base/"results/cadence-test.json").read_text())
    expected = ROOT/("F/bench/key_policy.py" if arch == "H" else "J/build/cadence_policy.py")
    digest = filehash(Path(policy.__file__))
    require(fixture["status"] == "PASS" and fixture["policy"] == digest == filehash(expected),
            "policy does not match the submission fixture or the on-chip control")
    files = fixture["files"]
    for path in (*host.values(), base/"build/cadence_session.sh", ROOT/"E/adapter/reader.py",
                 ROOT/"J/ddr/telemetry.py"):
        require(str(path.relative_to(ROOT)) in files, f"untested host file {path}")
    for name, recorded in files.items():
        require(filehash(ROOT/name) == recorded, f"stale submission fixture for {name}")
    return dict(hashes, image=filehash(image), policy_sha256=digest)


def session_index(arch, route, digest, requested):
    """Use the actual submission order, even if the CLI supplies groups out of order.

    A fresh SRAM session starts a new sequence. LPC7_RESET between trials
    preserves that sequence. Count intervening trials for a partial selection.
    """
    found = {}
    receipts = {}
    for tag in ("paired", "cadence"):
        for log in sorted(EVIDENCE.glob(f"session-{tag}{arch}-*/capture.log")):
            offset = 0
            session = str(log.parent.relative_to(ROOT))
            for line in log.read_text().splitlines():
                entry = re.match(r"^(\S+) (\d+) packets\b", line)
                if not entry:
                    continue
                directory = EVIDENCE/entry[1]
                count = int(entry[2])
                if directory in requested:
                    require(directory not in found, f"duplicate session record for {directory}")
                    path = log.parent/"trial-receipt.json"
                    load = json.loads(path.read_text())
                    require(load["image"] == str(route/"routed.bit") and load["sha256"] == digest and
                            load["load_verified"] is True and load["flash_programmed"] is False and
                            load["exit"] == 0 and load["part"] == "LFCPNX-100",
                            f"load receipt mismatch at {session}")
                    receipts[session] = filehash(path)
                    found[directory] = (session, offset, count)
                offset += count
    missing = requested - found.keys()
    require(not missing, f"{len(missing)} missing session log entries, first {min(missing, default='')}")
    return found, receipts


def telemetry(rows, w, h):
    # Each padded 16x16 block contributes one 272-byte reconstruction record.
    # The external controller moves 32 bytes per beat and up to 64 beats/burst.
    beats = ((w+63)//64)*((h+63)//64)*16*272//32
    first = int(rows[0]["generation"])
    snapshot_total = prior_total = 0
    ready_after_snapshot = 0
    for i, row in enumerate(rows):
        generation, prior, written, verified, replies, latency, rd, wr = counters = tuple(
            int(row[k]) for k in ("generation", "prior_beats", "write_beats", "verify_beats",
                                  "write_replies", "max_first_latency", "read_wait", "write_wait"))
        require(all(0 <= v <= MASK for v in counters) and generation == (first+i) & MASK,
                f"frame {i} invalid dword or stale generation")
        require(prior == (0 if int(row["key"]) else beats) and written == verified == beats and
                replies == (beats+63)//64 and latency < 32768, f"frame {i} invalid LPDDR4 completion")
        start, pack, begin, end, done, snapshot = (int(row[k]) for k in
            ("start_ns", "pack_start_ns", "ioctl_start_ns", "ioctl_end_ns", "done_ns", "snapshot_ns"))
        require(0 < start <= pack <= begin <= end <= done and snapshot > 0 and
                pack >= ready_after_snapshot and float(row["ready_ms"]) == (done-start)/1e6,
                f"frame {i} timing or snapshot boundary mismatch")
        ready_after_snapshot = done + snapshot
        snapshot_total += snapshot
        prior_total += prior
    return dict(generation_start=first, generation_end=generation, snapshot_ns=snapshot_total,
                prior_bytes=prior_total*32, written_bytes=beats*32*len(rows), verified_bytes=beats*32*len(rows))


def check_scene(directory, legacy, policy, hashes, ff, session_info):
    group = directory.parent.parent.name
    arch = group[5]
    period, detect, code, heights = TRIALS[group]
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
    for field, digest in hashes.items():
        require(meta[field] == digest, f"{field} digest mismatch")
    trace, stream = directory/"stream.csv", directory/"stream.obu"
    require(filehash(trace) == meta["trace_sha256"] and filehash(stream) == meta["obu_sha256"],
            "stream.csv or stream.obu digest mismatch")
    rows = replay.table(trace)
    session, offset, count = session_info
    require(len(rows) == len(meta["source_frames"]) == count > 0, "frame count mismatch")
    stats = telemetry(rows, w, h)
    frames = replay.camera(directory, meta, rows) if live else replay.video(meta, rows, group)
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
                    f"frame {i} unexpected host LAST transfer")
            n = int(row["bytes"])
            require(3 < n <= 8300, f"frame {i} bad packet length")
            payload = data.read(n)
            require(len(payload) == n and payload.startswith(replay.expected_header(n, w, h, key)),
                    f"frame {i} OBU boundary or header")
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
    require(output["last_bytes"] == stats["written_bytes"], "reconstructed record volume mismatch")
    output.update(stats, session=session, session_offset=offset, keys=len(keys), key_frames=keys,
                  cuts=cuts, period=period, auto_cut=detect, gain_code=code,
                  native_sha256=native.hexdigest(), trace_sha256=meta["trace_sha256"],
                  encode_sha256=initial, timeline=meta["timeline"], skipped=meta["timeline"] - len(rows))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("groups", nargs="+")
    parser.add_argument("--route", required=True, type=Path, help="directory containing the loaded routed.bit")
    parser.add_argument("-j", "--jobs", type=int, default=2)
    parser.add_argument("--ffmpeg", type=Path, default=FF)
    parser.add_argument("--expect", type=int, help="required number of unique scene receipts")
    args = parser.parse_args()
    if not args.ffmpeg.is_file() or args.jobs < 1:
        parser.error("Use the camera notebook Python or pass --ffmpeg PATH and a positive -j")
    start = time.monotonic()
    issues, seen, origins = {}, set(), {}
    report = dict(check_sha256=filehash(Path(__file__)), ffmpeg_sha256=filehash(args.ffmpeg),
                  replay_sha256=filehash(Path(replay.__file__)), repack_sha256=filehash(ROOT/"review/last.py"),
                  packet_sha256=filehash(ROOT/"B/encode.py"), decoders=CODECS, groups={}, issues=issues)
    try:
        planned = [inputs(arg) for arg in args.groups]
        arch, = {a for a, _ in planned}
        for _, dirs in planned:
            require(not seen.intersection(dirs), "duplicate receipt directory")
            seen.update(dirs)
        legacy = import_module(f"{arch}.verify.check_last")
        policy = import_module("H.bench.key_policy" if arch == "H" else "K.build.cadence_policy")
        route = args.route.resolve(strict=True)
        hashes = sources(arch, policy, route)
        sessions, loads = session_index(arch, route, hashes["image"], seen)
        require(CODECS == legacy.CODECS == ("libdav1d", "libaom-av1"), "both decoders required")
        report.update(arch=arch, route=str(route.relative_to(ROOT)), provenance=hashes, load_receipts=loads,
                      base_check_sha256=filehash(Path(legacy.__file__)),
                      lib_sha256=filehash(legacy.LIB) if legacy.FAST else None)

        def run(directory):
            try:
                return check_scene(directory, legacy, policy, hashes, args.ffmpeg, sessions[directory])
            except Exception as exc:
                return f"{type(exc).__name__}: {exc}"

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for group, (_, dirs) in zip(args.groups, planned):
                totals, reports = Counter(), {}
                for directory, result in zip(dirs, pool.map(run, dirs)):
                    label = directory.parent.name + "/" + directory.name
                    if isinstance(result, str):
                        issues[group+"/"+label] = result
                        continue
                    session = result["session"]
                    origin = (result["generation_start"] - result["session_offset"]) & MASK
                    if origin != origins.setdefault(session, origin):
                        issues[group+"/"+label] = "generation discontinuity between trials"
                        continue
                    reports[label] = result
                    totals.update({k: result[k] for k in ("pictures", "keys", "last_bytes", "prior_bytes",
                                                         "written_bytes", "verified_bytes", "snapshot_ns")})
                report["groups"][group] = dict(scenes=len(dirs), passed=len(reports), **totals, reports=reports)
        require(sources(arch, policy, route) == hashes, "capture sources changed while verifying")
        require(session_index(arch, route, hashes["image"], seen) == (sessions, loads), "session changed")
    except Exception as exc:
        issues["inputs"] = f"{type(exc).__name__}: {exc}"
    if args.expect is not None and len(seen) != args.expect:
        issues["total"] = f"expected {args.expect} scenes, found {len(seen)}"
    report.update(status="FAIL_OR_INCOMPLETE" if issues else "PASS", wall_s=round(time.monotonic()-start, 3))
    print(json.dumps(report, indent=2))
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
