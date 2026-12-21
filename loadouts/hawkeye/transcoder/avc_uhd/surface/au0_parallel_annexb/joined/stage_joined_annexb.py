"""Bind compact Annex B ingress to the exact shared I420 picture model."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
PARALLEL = HERE.parents[1] / "au0_parallel_picture"
sys.path[:0] = [str(HERE.parent / "coalesced"), str(HERE.parent), str(PARALLEL)]
from replay_coalesced_admission import BASELINE, BASELINE_SHA256, stage as compact_stage
from stage_au0_parallel_annexb import replace_once, sha
from replay_ping_pong_writer import BASE, BASE_SHA, GRANT, GRANT_SHA, stage as writer_stage, verify_isolated

RTL = HERE / "sony_au0_annexb_parallel_tb.sv"
TOP = RTL.stem
WRITER_RESULT = PARALLEL / "sony-au0-parallel-ping-pong-retained-grant.json"
WRITER_SHA256 = "359937c6119f4018640446468d864fcd80a42c2e2328a0007a8491924fff1f8a"
COMPACT_RESULT = HERE.parent / "coalesced/sony-au0-coalesced-admission.json"
COMPACT_SHA256 = "fda4d75ca016746d21a2d965b01a08700bc6b9a933129ab6d9041239cd72eacf"
REPLAY_HELPER = next(parent for parent in HERE.parents if (parent / "tests/hevc-native-replay/replay.py").is_file())


def pinned(path, identity):
    data = path.read_bytes()
    if sha(data) != identity:
        raise ValueError(f"sealed source receipt differs for {path}")
    return json.loads(data)


def driver_sources(writer_cpp, work):
    native = writer_cpp.with_name("parallel_picture_replay.inc").read_text()
    for first, last in (("void load_sources(", "void check_pixels("),
                        ("void drive_inputs(", "void observe_lane(")):
        native = native[:native.index(first)] + native[native.index(last):]
    start = native.index("void replay(")
    end = native.index("\nint main(", start)
    native = native[:start] + '#include "joined_replay.inc"\n}\n' + native[end:]
    native = replace_once(native, "            slice.sent = source.prefix_size;", """\
            slice.sent = field(dut.event_prefix_bytes, lane, 5);
            require(slice.sent >= 16 && slice.sent <= 18 && !(dut.event_prefix_last & mask) &&
                    field(dut.event_cabac_start_byte, lane, 5) == source.start &&
                    field(dut.slice_qpy, lane, 6) == source.slice_qp, "live Annex B slice header differs");
            for (unsigned byte = 0; byte < slice.sent; ++byte)
                require(field(dut.event_prefix, lane * 18 + slice.sent - 1 - byte, 8) == source.rbsp[byte],
                        "live Annex B slice prefix differs");""")
    native = replace_once(native, """\
            slice.sent += slice.pending;
            slice.pending = 0;""", """\
            const unsigned count = field(dut.slice_data_count, lane, 2);
            require(!(dut.slice_data_error & mask) && slice.sent + count <= source.rbsp.size(),
                    "live tail exceeded original RBSP");
            for (unsigned byte = 0; byte < count; ++byte)
                require(field(dut.slice_data, lane * 3 + byte, 8) == source.rbsp[slice.sent + byte],
                        "live spool byte differs from original RBSP");
            slice.sent += count;
            if (dut.slice_data_last & mask)
                require(slice.sent == source.rbsp.size(), "live tail ended early");""")
    native = replace_once(native, 'require(argc == 5, "usage: PARALLEL_AU0 VECTORS STOCK_I420 OUTPUT_I420 STALLED");',
                          'require(argc == 6, "usage: JOINED_AU0 VECTORS STOCK_I420 OUTPUT_I420 STALLED ANNEXB");')
    native = replace_once(native, "    replay(sources, read_picture(argv[2]), argv[3], stalled != 0);",
                          "    replay(sources, read_picture(argv[2]), argv[3], stalled != 0, argv[5]);")
    prior_top = "Vsony_au0_parallel_picture_tb"
    generated = work / f"{TOP}.cpp"
    generated.write_text(writer_cpp.read_text().replace(prior_top, f"V{TOP}"))
    (work / "parallel_picture_replay.inc").write_text(native.replace(prior_top, f"V{TOP}"))
    (work / "joined_replay.inc").write_bytes((HERE / "joined_replay.inc").read_bytes())
    return generated


def stage(args):
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True, exist_ok=False)
    original = pinned(BASELINE, BASELINE_SHA256)
    compact = pinned(COMPACT_RESULT, COMPACT_SHA256)
    writer = pinned(WRITER_RESULT, WRITER_SHA256)
    base, grant = pinned(BASE, BASE_SHA), pinned(GRANT, GRANT_SHA)
    verify_isolated(args.isolated)
    ingress, compact_sha = compact_stage(SimpleNamespace(work=work / "admission-source",
                                                         serial_stage=args.serial_stage,
                                                         verilator=args.verilator), original)
    if compact_sha != compact["generated_source_sha256"]:
        raise ValueError("compact admission sources differ from the replayed variant")
    writer_args = SimpleNamespace(output=work / "writer-source", staged=args.staged, linked=args.linked)
    writer_args.output.mkdir(mode=0o700)
    cfg, paths, writer_cpp, writer_stage_manifest = writer_stage(writer_args, base, grant)
    if (writer_stage_manifest["source_sha256"] != writer["source_sha256"] or
        sha((writer_args.output / "source-manifest.json").read_bytes()) != writer["source_manifest_sha256"]):
        raise ValueError("writer sources differ from the concurrent ping-pong receipt")
    if paths.keys() & compact_sha.keys():
        raise ValueError("duplicate source name between writer and compact admission")
    paths.update({name: ingress / name for name in compact_sha})
    paths[RTL.name] = RTL
    helper = run_path(str(REPLAY_HELPER / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](tool)
    common = ["--assert", "-Wall", "-Wno-PINCONNECTEMPTY", "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM",
              "-j", "1", "--top-module", TOP, f"-I{cfg['include_directory']}", cfg["lint_configuration"],
              *paths.values()]
    with (work / "lint.log").open("w") as log:
        subprocess.run([tool, "--lint-only", *common], env=env, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=60)
    cpp = driver_sources(writer_cpp, work)
    result = {
        "schema": "hawkeye-sony-au0-joined-annexb-stage-v1",
        "scope": "source-pinned original Annex B ingress joined to eight simultaneous I420 decoder lanes",
        "lint_passed": True,
        "rtl_replay_observed": False,
        "physical": False,
        "compact_receipt_sha256": COMPACT_SHA256,
        "parallel_writer_receipt_sha256": WRITER_SHA256,
        "rtl_sha256": {name: sha(path.read_bytes()) for name, path in paths.items()},
        "driver_sha256": {name: sha((work / name).read_bytes()) for name in
                          (cpp.name, "parallel_picture_replay.inc", "joined_replay.inc")},
    }
    (work / "stage.json").write_text(json.dumps(result, indent=2) + "\n")
    return result, tool, env, common, cpp


def parser():
    options = argparse.ArgumentParser(description=__doc__)
    for name in ("serial-stage", "staged", "linked", "isolated", "work"):
        options.add_argument(f"--{name}", type=Path, required=True)
    options.add_argument("--verilator", default="verilator")
    return options


if __name__ == "__main__":
    stage(parser().parse_args())
