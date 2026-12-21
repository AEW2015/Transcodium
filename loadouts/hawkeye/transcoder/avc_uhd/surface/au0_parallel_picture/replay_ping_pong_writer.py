#!/usr/bin/env python3
"""Measure exact concurrent Sony AU0 with retained grants and two writer bands."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from shutil import disk_usage
import subprocess

from replay_retained_writer_grant import BASE, BASE_SHA, prepare, model
from stage_au0_parallel_picture import HERE, NATIVE, PINS, digest, require
from stage_i420_ping_pong import BASE as STORE, BASE_SHA as STORE_SHA, candidate as ping_pong_store
from verify_au0_parallel_replay import observe


GRANT = HERE / "sony-au0-parallel-retained-writer-grant.json"
GRANT_SHA = "1112bc0d00f6c2400eb71f952d1c7fc76fabf6f21c8dd46e47a19094d973af8c"
PING_PONG_SHA = "740dfc2d9785c02246759658eb3caff3a8ef4e4b27ec5d71ba692b5fbe1c4e2e"
ISOLATED_SHA = "948055e8ba69b21b9340b9ce8041a61345419bbc984ce26786c0eab766604985"
ISOLATED_SUMMARY_SHA = "ca1890fecd80b53d4eab3c4f3465ed5f73b367f12f9378e72577c730ab98ef41"


def verify_isolated(path):
    identity = digest(path)
    proof = json.loads(path.read_text())
    if identity == ISOLATED_SUMMARY_SHA:
        require(proof["candidate_receipt_sha256"] == ISOLATED_SHA and proof["candidate_sha256"] == PING_PONG_SHA and
                proof["directed_replay_verified"] and proof["fault_ddr_writes_confined_to_first_band"],
                "checked-in directed writer summary differs from the isolated proof")
        counts = proof["candidate_observations"]
    else:
        require(identity == ISOLATED_SHA and proof["source_sha256"][STORE.name] == PING_PONG_SHA,
                "isolated native writer receipt differs")
        counts = proof["observations"]
    require(counts["native-p-stalled"]["responses_retired_before_completion"] == 388800 and
            counts["ddr-fault"]["exact_aligned_32_byte_writes"] == 8,
            "isolated store did not pass exact stock writes and bounded fault drain")


def stage(args, base, grant):
    build, paths, cpp, manifest = prepare(args, base)
    output = args.output / "source-manifest.json"
    require(digest(output) == grant["source_manifest_sha256"] and manifest["source_sha256"] == grant["source_sha256"],
            "original retained-grant sources or concurrent test driver differ")
    original = paths[STORE.name].read_bytes()
    require(sha256(original).hexdigest() == STORE_SHA, "lower writer control differs from sealed retained-grant source")
    new_store = ping_pong_store(original)
    require(sha256(new_store).hexdigest() == PING_PONG_SHA, "generated store differs from the isolated ping-pong proof")
    staged = args.output / STORE.name
    staged.write_bytes(new_store)
    paths[STORE.name] = staged
    manifest["source_sha256"][STORE.name] = PING_PONG_SHA
    manifest["retained_grant_control_sha256"] = GRANT_SHA
    manifest["isolated_ping_pong_writer_sha256"] = ISOLATED_SHA
    output.write_text(json.dumps(manifest, indent=2) + "\n")
    return build, paths, cpp, manifest


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "staged", "linked", "isolated", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--action", choices=("stage", "lint", "replay"), default="stage")
    args = parser.parse_args()
    require(all(digest(path) == sha for path, sha in ((BASE, BASE_SHA), (GRANT, GRANT_SHA), (NATIVE, PINS[NATIVE]))),
            "sealed concurrent controls differ")
    base, grant, native = (json.loads(path.read_text()) for path in (BASE, GRANT, NATIVE))
    verify_isolated(args.isolated)
    vectors, stock = args.native / "private-picture-vectors.txt", args.oracle / "stock.i420"
    require(digest(vectors) == "bd7ab22c0cbf9302a97d8ea7e82923d9785d53f64083b219850aa9e6abe544ae" and
            digest(stock) == native["stock_i420_sha256"] == base["stock_i420_sha256"] == grant["stock_i420_sha256"],
            "original source vectors or independent I420 stock image differ")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    free = disk_usage(args.output.parent).free
    require(args.action != "replay" or (memory >= 13 * 1024**2 and free >= 8 * 1024**3 + 768 * 1024**2),
            "combined concurrent build requires projected disk and memory headroom")
    args.output.mkdir(mode=0o700)
    cfg, paths, cpp, manifest = stage(args, base, grant)
    if args.action == "stage":
        print("Staged the exact retained-grant and ping-pong writer sources", flush=True)
        return
    binary, resources = model(args, cfg, paths, cpp)
    if args.action == "lint":
        print("Combined retained-grant and ping-pong writer lint passed", flush=True)
        return
    capture, log = args.output / "private-ddr-i420.raw", args.output / "replay.log"
    with log.open("xb") as stream:
        execution = subprocess.run([binary, vectors, stock, capture, "1"], cwd=args.output,
                                   stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    lines = log.read_text().splitlines()
    require(execution.returncode == 0 and digest(capture) == grant["stock_i420_sha256"],
            f"combined writer replay failed: {' | '.join(lines[-5:])}")
    observed = observe(lines, native["native_slice_boundaries"], True, require_writer_backpressure=False)
    before, after = grant["observed"]["publication_cycle"], observed["publication_cycle"]
    result = {"schema": "hawkeye-sony-au0-parallel-ping-pong-retained-grant-v1", "physical": False,
              "native_parallel_control_sha256": BASE_SHA, "retained_grant_control_sha256": GRANT_SHA,
              "isolated_ping_pong_writer_sha256": ISOLATED_SHA, "source_manifest_sha256": digest(args.output / "source-manifest.json"),
              "source_sha256": manifest["source_sha256"], "linked_model_sha256": digest(binary), "build_resources": resources,
              "build_mem_available_before_kib": memory, "build_disk_free_before_bytes": free,
              "stalled": True, "stock_i420_sha256": digest(capture), "replay_log_sha256": digest(log),
              "retained_grant_publication_cycles": before, "published_cycles_saved_against_retained_grant": before - after,
              "published_cycles_saved_against_original_writer": base["observed"]["publication_cycle"] - after,
              "cycles_over_30_hz_slot_at_assumed_125_mhz": after - 125_000_000 // 30,
              "cycles_over_32_hz_slot_at_assumed_125_mhz": after - 125_000_000 // 32, "observed": observed}
    (args.output / "sony-au0-parallel-ping-pong-retained-grant.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"Exact combined AU0 published in {after:,} clocks, {before - after:,} fewer than retained grant alone", flush=True)


if __name__ == "__main__":
    main()
