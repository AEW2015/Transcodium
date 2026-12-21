#!/usr/bin/env python3
"""A/B replay for a registered cross-lane writer grant retained across completed pairs."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess

from measure_parallel_writer_attribution import BASE, BASE_SHA
from stage_au0_parallel_picture import AVC, HERE, NATIVE, PINS, digest, require, serial
from stage_au0_parallel_replay import INCLUDE, MODEL, RTL_STAGE_SHA, TOP
from verify_au0_parallel_replay import observe


WRITER = "avc_uhd_au0_picture_surface.sv"
WRITER_SHA = "c68dc6d8326f417af50544c6a889314130a356126ffbbc3b29008e27081ba4ea"


def retained_writer(original):
    require(sha256(original).hexdigest() == WRITER_SHA, "writer differs from the exact shared native control")
    source = serial.change(original.decode(), "logic [2:0] owner, next_owner, candidate;", "logic [2:0] owner, next_owner, candidate, scan_start;")
    source = serial.change(source, """    always_comb begin
        found = 0;
        candidate = next_owner;
        for (int offset = 0; offset < 8; offset++) begin
            logic [2:0] lane;
            lane = next_owner + 3'(offset);
            if (!found && (lane_awvalid[lane] || lane_wvalid[lane])) begin""", """    // The active owner's offers still belong to the old pair. A different
    // lane cannot consume either channel until its grant is registered.
    assign scan_start = locked ? owner + 3'd1 : next_owner;
    always_comb begin
        found = 0;
        candidate = scan_start;
        for (int offset = 0; offset < 8; offset++) begin
            logic [2:0] lane;
            lane = scan_start + 3'(offset);
            if (!found && (!locked || lane != owner) && (lane_awvalid[lane] || lane_wvalid[lane])) begin""")
    source = serial.change(source, """                if (pair_complete) begin
                    locked <= 0;
                    next_owner <= owner + 1'b1;
                end""", """                if (pair_complete) begin
                    locked <= found;
                    if (found) owner <= candidate;
                    aw_sent <= 0;
                    w_sent <= 0;
                    next_owner <= owner + 1'b1;
                end""")
    return serial.change(source, "endmodule\n", """    assert property (@(posedge clk) disable iff (reset)
        locked && !pair_complete |=> locked && $stable(owner));
    assert property (@(posedge clk) disable iff (reset)
        locked && pair_complete && found |=> locked && owner == $past(candidate) && !aw_sent && !w_sent);
    assert property (@(posedge clk) disable iff (reset)
        locked && pair_complete && !found |=> !locked);
endmodule
""").encode()


def prepare(args, base):
    rtl_stage = args.staged / "sony-au0-parallel-retimed-stage.json"
    checked_stage = args.linked / "sony-au0-parallel-retimed-replay-preflight.json"
    require(digest(rtl_stage) == RTL_STAGE_SHA and digest(checked_stage) == base["preflight_sha256"],
            "original parallel RTL or harness receipt differs")
    staged, checked, build = (json.loads(path.read_text()) for path in
        (rtl_stage, checked_stage, args.staged / "parallel-build-inputs.json"))
    paths = {p.name: p for p in map(Path, build["source_paths"])}
    require(len(paths) == len(build["source_paths"]) and {name: digest(path) for name, path in paths.items()} == staged["source_sha256"] and
            build["top"] == TOP.stem and digest(Path(build["lint_configuration"])) ==
            "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245", "parallel model source fingerprint differs")
    original_cpp = args.linked / f"{TOP.stem}.cpp"
    original_inc = args.linked / INCLUDE.name
    require(digest(original_cpp) == checked["cpp_source_sha256"] and digest(original_inc) == checked["driver_include_sha256"],
            "canonical concurrent harness differs")
    writer = args.output / WRITER
    writer.write_bytes(retained_writer(paths[WRITER].read_bytes()))
    paths[WRITER] = writer
    cpp = args.output / original_cpp.name
    cpp.write_bytes(original_cpp.read_bytes())
    include = args.output / original_inc.name
    include.write_bytes(original_inc.read_bytes())
    manifest = {"native_parallel_control_sha256": BASE_SHA, "source_stage_sha256": RTL_STAGE_SHA,
                "source_sha256": {name: digest(path) for name, path in paths.items()} |
                {cpp.name: digest(cpp), include.name: digest(include)}}
    (args.output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return build, paths, cpp, manifest


def model(args, cfg, paths, cpp):
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](tool)
    common = ["--assert", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--top-module", TOP.stem,
              f"-I{cfg['include_directory']}", cfg["lint_configuration"], *paths.values()]
    if args.action == "lint":
        with (args.output / "lint.log").open("xb") as log:
            subprocess.run([tool, "--lint-only", *common], stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=60)
        return None, None
    obj = args.output / "obj"
    resources = args.output / "build.resources"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        tool, "--cc", "--exe", "--build", "--output-split", "10000", "--output-split-cfuncs", "1000",
                        "--Mdir", obj, *common, cpp], stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=240)
    print(f"Retained-grant C++ linked, {resources.read_text().strip()}", flush=True)
    return obj / MODEL, resources.read_text().strip()


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "staged", "linked", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--action", choices=("stage", "lint", "replay"), default="stage")
    args = parser.parse_args()
    require(digest(BASE) == BASE_SHA and digest(NATIVE) == PINS[NATIVE], "original parallel or native reference differs")
    base, native = (json.loads(path.read_text()) for path in (BASE, NATIVE))
    vectors, stock = args.native / "private-picture-vectors.txt", args.oracle / "stock.i420"
    require(digest(vectors) == "bd7ab22c0cbf9302a97d8ea7e82923d9785d53f64083b219850aa9e6abe544ae" and
            digest(stock) == native["stock_i420_sha256"] == base["stock_i420_sha256"], "original A/B fixture changed")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    free = disk_usage(args.output.parent).free
    require(args.action != "replay" or (memory >= 13 * 1024**2 and free >= 8 * 1024**3 + 768 * 1024**2),
            "retained-grant concurrent build requires projected disk and memory headroom")
    args.output.mkdir(mode=0o700)
    cfg, paths, cpp, manifest = prepare(args, base)
    if args.action == "stage":
        print("Retained cross-lane grant staged", flush=True)
        return
    binary, resources = model(args, cfg, paths, cpp)
    if args.action == "lint":
        print("Retained cross-lane grant lint passed", flush=True)
        return
    capture, log = args.output / "private-ddr-i420.raw", args.output / "replay.log"
    with log.open("xb") as stream:
        execution = subprocess.run([binary, vectors, stock, capture, "1"], cwd=args.output,
                                   stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    lines = log.read_text().splitlines()
    require(execution.returncode == 0 and digest(capture) == base["stock_i420_sha256"],
            f"retained-grant replay failed: {' | '.join(lines[-5:])}")
    observed = observe(lines, native["native_slice_boundaries"], True)
    before, after = base["observed"]["publication_cycle"], observed["publication_cycle"]
    result = {"schema": "hawkeye-sony-au0-parallel-retained-writer-grant-v1", "physical": False,
              "native_parallel_control_sha256": BASE_SHA, "source_manifest_sha256": digest(args.output / "source-manifest.json"),
              "source_sha256": manifest["source_sha256"], "linked_model_sha256": digest(binary), "build_resources": resources,
              "build_mem_available_before_kib": memory, "build_disk_free_before_bytes": free,
              "stalled": True, "stock_i420_sha256": digest(capture), "replay_log_sha256": digest(log),
              "baseline_publication_cycles": before, "published_cycles_saved": before - after,
              "cycles_over_30_hz_slot_at_assumed_125_mhz": after - 125_000_000 // 30,
              "cycles_over_32_hz_slot_at_assumed_125_mhz": after - 125_000_000 // 32, "observed": observed}
    (args.output / "sony-au0-parallel-retained-writer-grant.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"Exact AU0 published in {after:,} clocks, {before - after:,} fewer than the original grant", flush=True)


if __name__ == "__main__":
    main()
