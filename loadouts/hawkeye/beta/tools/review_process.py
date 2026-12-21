"""Offline cross-check of a retained camera case chain against reviewed outside digests."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from process_trial import OVERLAP, MP4, admission, check_predecessor, digest, require, Snapshot
from handoff import check_handoff, Process
from review_clock import effective

REFERENCE = "ad5eb29d2c0234fc70963fc87818e0fb29a64e4565d4f683fda78898add3aad4"


def read(path):
    return json.loads(path.read_bytes())


def observe(folder, report, label, key, signature, expires):
    row = read(folder / (label + ".json"))
    st = read(folder / (label + ".sdk.json"))
    snap = Snapshot(**report[key])
    busy = snap.state == "busy"
    require(st == row["status"] and row["identity"] == signature and
            row["snapshot"] == report[key] and
            snap.session == sha256(json.dumps(signature).encode()).hexdigest(), "snapshot identity")
    require(st["link"] == "Gen3 x1" and st["address"] == "0000:02:00.0" and
            st["firmware"] == signature[4][:16] and effective(st["expires"], expires) and
            st["boot_ms"] == signature[-1] and 430 <= st["boot_ms"] <= 9005, "startup")
    require((st["state"], st["opens"], st["completed"], st["remaining"]) ==
            (snap.state, snap.opens, snap.completed, 108000 - snap.accepted), "driver counters")
    require(row["command"] & 7 == (6 if busy else 2) and row["refs"] == int(busy) and
            snap.owner_absent is (not busy) and snap.master_disabled is (not busy) and
            snap.parked is (not busy and snap.opens > 0), "owner, park or bus master")


def output(folder, result, first, ref):
    require(Path(result["output"]).name == "owner.mp4" and result["frames"] == 135 and
            result["first_sequence"] == first and result["next_sequence"] == first + 135 and
            result["mp4_sha256"] == digest(folder / "owner.mp4") == ref["output_sha256"] == MP4,
            "camera output")
    frames = (folder / "frames.jsonl").read_text().splitlines()
    require(len(frames) == len(ref["annex_b_hashes"]) == 135, "picture count")
    stream = sha256()
    last = 0
    for i, line in enumerate(frames):
        frame = json.loads(line)
        raw = (folder / f"frame-{i}.hevc").read_bytes()
        require(frame["index"] == i and frame["sequence"] == first + i and
                frame["bytes"] == len(raw) > 0 and type(frame["elapsed_ns"]) is int and
                frame["elapsed_ns"] > last and
                frame["sha256"] == sha256(raw).hexdigest() == ref["annex_b_hashes"][i],
                f"invalid frame {i}")
        last = frame["elapsed_ns"]
        stream.update(raw)
    require(stream.hexdigest() == ref["annex_b_sha256"], "reassembled stream")
    pre, run, post, wall, cpu, fps = (result[k] for k in
        ("preflight_seconds", "pcie_encode_seconds", "mux_verify_seconds",
         "total_seconds", "host_cpu_seconds", "encode_fps"))
    require(all(math.isfinite(t) and t >= 0 for t in (pre,run,post,wall,cpu,fps)) and
            run > 0 and result["source_seconds"] == 4.5045 and math.isclose(wall, pre + run + post)
            and math.isclose(fps, 135 / run), "API timing")
    return dict(api_encode_fps=fps, api_file_fps=135 / wall, host_cpu_seconds=cpu)


def audit(folders, expected, kit, pair, boot, expires, ref):
    prior = previous = signature = None
    results = []
    for folder in folders:
        path = folder / "receipt.json"
        require(path.is_file() and not path.is_symlink(), "missing receipt")
        receipt = digest(path)
        row = read(path)
        mode = row["mode"]
        require(row["pass"] is True and not any(k in row for k in ("exception","errors")) and
                row["previous"] == previous and row["kit"] == kit, "receipt chain")
        overlap = mode in OVERLAP
        has_file = mode in ("first", "normal", "successor")
        require(overlap or has_file, "unknown case")
        labels = {"before":"before", "stopped":"stopped"}
        if overlap:
            labels.update({"overlap":"overlapping","after-contender":"overlapping"})
        roles = ["owner", "contender"] if overlap else ["owner"]
        items = {k + suffix for k in labels for suffix in (".json", ".sdk.json")}
        items.update(k + suffix for k in roles for suffix in (".stdout", ".stderr", ".exit.json"))
        if overlap:
            items.add("barrier")
        if has_file:
            items.update({"owner.mp4","frames.jsonl"})
            items.update(f"frame-{i}.hevc" for i in range(135))
        require(set(row["hashes"]) == items, "evidence set")
        for p in folder.iterdir():
            require(not p.is_symlink(), "linked evidence")
            if p.is_dir() and mode == "abrupt" and p.name.startswith(".hawkeye-"):
                # SIGKILL can leave an empty temporary elementary stream.
                require(all(f.name == "video.hevc" and not f.is_symlink() and f.is_file() and
                            f.stat().st_size == 0 for f in p.iterdir()), "review crash leftovers")
            else:
                require(p.is_file() and p.name in items | {"receipt.json"}, "unexpected evidence")
        for name in items:
            require(digest(folder / name) == row["hashes"][name], "changed " + name)
        before = Snapshot(**row["before"])
        admission(mode, before, prior)
        check_predecessor(row)
        if signature is None:
            signature = read(folder / "before.json")["identity"]
            require(len(signature) == 7 and signature[0] == boot and signature[1] > 0 and
                    signature[2:6] == [kit,pair["build_id"],pair["base_id"],pair["sof_sha256"]],
                    "wrong boot or build")
        for label,key in labels.items():
            observe(folder, row, label, key, signature, expires)
        diagnostics = {}
        for role in roles:
            proc = Process(**row[role])
            require(read(folder / (role+".exit.json")) == dict(pid=proc.pid,exit=proc.exit_code),
                    "worker exit")
            log = folder / (role+".stderr")
            if log.stat().st_size:
                diagnostics[role] = dict(bytes=log.stat().st_size, sha256=row["hashes"][log.name])
        raw = (folder / "owner.stdout").read_bytes()
        if overlap:
            ack, sep, raw = raw.partition(b"\n")
            require((folder / "barrier").read_bytes() == b"!" and sep and
                    ack == ("ACK "+mode).encode() and
                    read(folder / "contender.stdout")["error"] == "busy", "barrier or Busy")
        metrics = {}
        if has_file:
            metrics = output(folder, json.loads(raw), before.accepted, ref)
        elif mode == "cancel":
            require(json.loads(raw)["error"] == "interrupted", "cancellation")
        else:
            require(not raw, "unexpected crash output")
        if prior:
            require(prior["owner"]["pid"] != row["owner"]["pid"], "reused PID")
        if mode == "successor":
            check_handoff(prior["mode"], Snapshot(**prior["before"]), Process(**prior["owner"]),
                          Process(**prior["contender"]), Snapshot(**prior["overlapping"]),
                          before, Process(**row["owner"]), Snapshot(**row["stopped"]))
        results.append(dict(mode=mode, receipt=receipt, stderr=diagnostics, **metrics))
        previous, prior = receipt, row
    require(results and previous == expected, "final receipt")
    return dict(scope="Offline process and camera ledger review", qualified=False, cases=results,
                stderr_review_required=any(r["stderr"] for r in results),
                opens=prior["stopped"]["opens"], completed=prior["stopped"]["completed"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    for key in ["final-sha256","kit-sha256","pair-sha256","boot"]:
        parser.add_argument("--"+key, required=True)
    parser.add_argument("--expires", type=int, required=True,
                        help="Fixed valid_until from the signed grant, in UTC seconds")
    parser.add_argument("--pair", type=Path, required=True)
    parser.add_argument("--camera-reference", type=Path, required=True)
    a = parser.parse_args()
    require(digest(a.pair)==a.pair_sha256 and digest(a.camera_reference)==REFERENCE, "review inputs")
    print(json.dumps(audit(a.folders, a.final_sha256, a.kit_sha256, read(a.pair), a.boot,
                           a.expires, read(a.camera_reference)), indent=2))
