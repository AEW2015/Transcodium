#!/usr/bin/env python3
"""Run or score the two-slot P3 native ProRes-to-AVC models."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import subprocess
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / "hevc-native-replay"
RECIPE = "prores-avc-1080p-native-duplex"
PROJECT = "hawkeye_prores_av1_fit"
PROFILE = SimpleNamespace(
    recipe=RECIPE,
    persona=3,
    base_id="b3c0d9cdf5da315ca679a1f1507bffd35d7b9e78138b4706a860329336d3ca5d",
    recipe_sha256="582cf26d1f23df97f7736d0a8ef11d3057b79f2c9c877dae7a165444cb1d044c",
)
FIXTURE_SHA256 = "16f6e7088157e22d6d8cc46155daa6719763db8601bea77d1f620512374262b9"
RETRY_AVC_SHA256 = "c470cce4763642cf11429fca2e0422b71972efa414eaea2c3d0c5a61ff24b9fe"
RETRY_I420_SHA256 = "f2f4c8767b23848c1b48388aae70e221abc5fc91b93c0d7fbeb1697883f06d3f"
HEADER_SHA256 = "1ed76f491e426bba5007554f6ff9c861ee40122056a98e29cb660b4c3a4d77ee"
HELPER = runpy.run_path(str(SHARED / "replay.py"))
checked = HELPER["checked"]
require = HELPER["require"]


def fixture_files(root):
    manifest = json.loads(checked(HERE / "fixture-manifest.json", FIXTURE_SHA256).read_bytes())
    for field, ext in (("input", "prores"), ("output", "h264")):
        group = sha256()
        for index, row in enumerate(manifest["frames"]):
            path = checked(root / f"frame-{index}.{ext}", row[f"{field}_sha256"])
            data = path.read_bytes()
            require(len(data) == row[f"{field}_bytes"], f"asset extent differs for {path.name}")
            group.update(data)
        require(group.hexdigest() == manifest["input_sha256" if field == "input" else "capture_sha256"],
                f"the combined {field} oracle differs")
    return manifest


def assemble_fault_fixture(project, source, output):
    # The fault advances the alternating IDR prefix before the same-slot retry.
    header = checked(project / "codec-rtl/avc_intra_pcm_headers.svh", HEADER_SHA256).read_text()
    first, second = (bytes(int(piece, 16) for piece in re.findall(r"8'h([0-9a-fA-F]{2})", body))
                     for body in re.findall(r"Header[01] \[HeaderBytes\] = '\{(.*?)\};", header, re.S))
    first_oracle = (source / "frame-6.h264").read_bytes()
    second_oracle = (source / "frame-7.h264").read_bytes()
    require(len(first) == len(second) == 52 and first_oracle.startswith(first) and second_oracle.startswith(second)
            and [index for index, pair in enumerate(zip(first, second, strict=True)) if pair[0] != pair[1]] == [49, 50, 51],
            "the pinned alternating AVC headers differ")
    retry = second + first_oracle[len(first):]
    require(sha256(retry).hexdigest() == RETRY_AVC_SHA256, "the same-slot retry oracle differs")
    output.mkdir()
    (output / "frame-0.h264").write_bytes(retry)
    for idx in range(6):
        (output / f"frame-{idx}.prores").symlink_to(source / f"frame-{idx + 6}.prores")
        if idx:
            (output / f"frame-{idx}.h264").symlink_to(source / f"frame-{idx + 6}.h264")


def write_header(path, rows, mode):
    index = "NUM_PICTURES" if mode == "mixed" else "6"
    header = ["localparam int NUM_PICTURES = 12;"] if mode == "mixed" else []
    for kind in ("input", "output"):
        sizes = ", ".join(str(row[f"{kind}_bytes"]) for row in rows)
        header.append(f"localparam int {kind}_bytes [{index}] = '{{{sizes}}};")
    path.write_text("\n".join(header) + "\n")


def build(project, recipe, output, mode, rows, verilator, jobs, lint_only):
    tool = HELPER["resolve_tool"](verilator)
    sources = list(HELPER["project_arguments"](project, recipe, PROFILE))
    write_header(output / "fixed_avc_fixture.svh", rows, mode)
    entry = output / "obj/Vhawkeye_pio_replay_tb"
    compile_mode = ["--lint-only"] if lint_only else ["--binary", "-j", str(jobs), "--Mdir", str(entry.parent),
                                                       "-CFLAGS", "-O2"]
    args = [str(tool), *compile_mode, "--timing", "--assert", "-Wno-fatal",
            "--top-module", "hawkeye_pio_replay_tb", f"-I{output}", *sources,
            str(SHARED / "rtl/ip_model.sv"), str(HERE / "rtl/bank_a_model.sv"),
            str(SHARED / "rtl/arria10_pr_avmm_bfm.sv"), str(HERE / "rtl" / f"{mode}_tb.sv")]
    HELPER["run_logged"](args, project, output / "build.log", HELPER["verilator_environment"](tool))
    return entry


def events(text, marker):
    rows = []
    for line in text.splitlines():
        if line.startswith(marker + " "):
            fields = re.findall(r"(\w+)=(\d+)", line)
            require(len({key for key, _ in fields}) == len(fields), f"duplicate field in {marker}")
            rows.append({key: int(value) for key, value in fields})
    return rows


def decode_hash(capture, ffmpeg, expected):
    tool = HELPER["resolve_tool"](ffmpeg)
    output = subprocess.check_output([str(tool), "-nostdin", "-v", "error", "-xerror", "-f", "h264",
                                      "-i", str(capture), "-pix_fmt", "yuv420p", "-c:v", "rawvideo",
                                      "-f", "hash", "-"], text=True).strip()
    require(output == f"SHA256={expected}", "independent FFmpeg I420 reconstruction differs")
    return expected


def score_mixed(text, capture, manifest, ffmpeg):
    checked(capture, manifest["capture_sha256"])
    frames = manifest["frames"]
    with capture.open("rb") as stream:
        for row in frames:
            data = stream.read(row["output_bytes"])
            require(len(data) == row["output_bytes"] and sha256(data).hexdigest() == row["output_sha256"],
                    f"native capture differs at frame {row['sequence']}")
        require(not stream.read(1), "unexpected native capture tail")
    observed = events(text, "PCM_NATIVE_PACED")
    periods = manifest["release_period_ns"]
    releases = [row["scheduled_release_ns"] for row in observed]
    require(len(releases) == 12 and releases == [releases[0] + index * periods for index in range(12)],
            "mixed replay did not follow the absolute 32 Hz release grid")
    issues, decodes, readers, fences, transfers = (events(text, f"PCM_DETAIL_{name}") for name in
                                                  ("ISSUE", "DECODE", "READER", "FENCE", "DMA"))
    summary, = events(text, "PCM_NATIVE_PACED_PASS")
    expected_pairs = sum((frame["output_bytes"] + 31) // 32 for frame in frames)
    require(summary["frames"] == 12 and summary["native_duplex"] == summary["codec_and_dma"] == 1 and
            summary["writer_pairs"] == summary["writer_responses"] == expected_pairs and
            summary["owner_credit_peak"] <= summary["writer_credit_peak"] <= 16,
            "native model did not prove overlap or drain all writes")
    timing = []
    for index, (host, issue, dec, reader, fence, transfer, frame) in enumerate(
            zip(observed, issues, decodes, readers, fences, transfers, frames, strict=True)):
        require({row["sequence"] for row in (host, issue, dec, reader, fence, transfer, frame)} == {index},
                f"incorrect completion or codec tag at {index}")
        require(host["scheduled_release_ns"] <= host["upload_started_ns"] < host["uploaded_ns"] <= issue["ns"] <=
                dec["ns"] < reader["ns"] < fence["ns"] <= host["fenced_ns"] < host["host_complete_ns"] <=
                summary["drained_ns"] and issue["ns"] <= host["submitted_ns"] < reader["ns"],
                f"upload, submit, codec and native fence sequence out of order for {index}")
        if index >= 2:
            require(observed[index - 2]["host_complete_ns"] <= host["upload_started_ns"], "host reused a leased slot")
        padded_input = (frame["input_bytes"] + 31) // 32 * 32
        padded_output = (frame["output_bytes"] + 31) // 32 * 32
        require(transfer["h2c_bytes"] == padded_input and transfer["h2c_requests"] == (padded_input + 255) // 256 and
                transfer["h2c_parts"] == (padded_input + 127) // 128 and transfer["h2c_full"] == padded_input // 256 and
                transfer["h2c_max_bytes"] == 256 and transfer["h2c_max_part_bytes"] == 128 and
                transfer["c2h_bursts"] == (padded_output + 255) // 256 and transfer["c2h_beats"] * 32 == padded_output and
                transfer["c2h_max_arlen"] == 7, f"native transfer extent or burst size differed at {index}")
        timing.append({**host, "group": frame["group"], "issue_ns": issue["ns"], "decode_started_ns": dec["ns"],
                       "reader_started_ns": reader["ns"], "codec_fenced_ns": fence["ns"], "native_transfer": transfer})
    complete = [row["host_complete_ns"] for row in observed]
    require(all(a < b for a, b in zip(complete, complete[1:])), "native completions were unordered")
    worst = max(ack - release for ack, release in zip(complete, releases, strict=True))
    fps = 11_000_000_000 / (complete[-1] - complete[0])
    require(worst < 50_000_000 and fps > 30, "native model missed its 50 ms or >30 fps bound")
    return {"exact_pictures": len(timing), "first_to_last_ack_fps": fps, "worst_release_to_ack_ns": worst,
            "misses_50ms": 0, "encoded_sha256": manifest["capture_sha256"],
            "ffmpeg_i420_sha256": decode_hash(capture, ffmpeg, manifest["i420_sha256"]["ffmpeg"]),
            "writer": summary, "frames": timing}


def score_fault(text, capture, ffmpeg):
    checked(capture, RETRY_AVC_SHA256)
    rejected, = events(text, "PCM_NATIVE_WRITE_ERROR_FENCED")
    drained, = events(text, "PCM_NATIVE_WRITE_FAULT_PASS")
    uploaded = events(text, "AVC_DUPLEX_UPLOADED")
    recovered, = events(text, "AVC_DUPLEX_NATIVE_EXACT")
    require([row["sequence"] for row in uploaded] == [0, 2] and recovered["sequence"] == 2 and
            recovered["bytes"] == capture.stat().st_size, "same-slot replay did not retire the expected tag")
    require(rejected["status"] == 0xA2 and rejected["bytes"] == 0 and rejected["writer_bad_debt"] == 9 and
            drained["rejected_pairs"] == rejected["writer_pairs"] and
            drained["writer_pairs"] == drained["writer_responses"] == drained["owner_pairs"] == drained["owner_responses"]
            and drained["owner_credit_peak"] <= drained["writer_credit_peak"] <= 16,
            "failed picture published data or retained debt")
    return {"rejected": rejected, "drained": drained, "same_slot": recovered, "recovered_sha256": RETRY_AVC_SHA256,
            "ffmpeg_i420_sha256": decode_hash(capture, ffmpeg, RETRY_I420_SHA256)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("mixed", "fault"), required=True)
    parser.add_argument("--fixture", type=Path, required=True, help="external 12-picture fixture directory")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("run", "lint"):
        command = sub.add_parser(action)
        command.add_argument("project", type=Path)
        command.add_argument("output", type=Path)
        command.add_argument("--recipe", type=Path, default=HERE.parents[1] / "quartus" / RECIPE)
        command.add_argument("--verilator", default="verilator")
        command.add_argument("--jobs", type=int, default=1)
    assess = sub.add_parser("score")
    assess.add_argument("trace", type=Path)
    assess.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        fixture = args.fixture.resolve()
        manifest = fixture_files(fixture)
        if args.action != "score":
            project, output = args.project.resolve(), args.output.resolve()
            require(args.jobs >= 1, "--jobs must be positive")
            output.mkdir(parents=True)
            rows = manifest["frames"] if args.mode == "mixed" else manifest["frames"][6:]
            binary = build(project, args.recipe.resolve(), output, args.mode, rows, args.verilator,
                           args.jobs, args.action == "lint")
            if args.mode == "fault":
                assemble_fault_fixture(project, fixture, output / "retry-fixture")
                fixture = output / "retry-fixture"
            if args.action == "lint":
                print(output / "build.log")
                return
            args.trace, args.capture = output / "run.log", output / "capture.h264"
            mode = ["+paced32", "+timeout-ns=800000000"] if args.mode == "mixed" else [
                "+egress-write-fault", "+timeout-ns=700000000"]
            HELPER["run_logged"]([str(binary), f"+fixture={fixture}", f"+capture={args.capture}", *mode],
                                 project, args.trace)
        text = args.trace.read_text()
        require(len(events(text, "AVC_DUPLEX_IDENTIFIED")) == 1 and
                events(text, "AVC_DUPLEX_IDENTIFIED")[0]["persona"] == PROFILE.persona, "expected P3 board identity")
        proof = score_mixed(text, args.capture, manifest, args.ffmpeg) if args.mode == "mixed" else score_fault(
            text, args.capture, args.ffmpeg)
        proof.update(mode=args.mode, fixture_manifest_sha256=FIXTURE_SHA256, scope="P3 board-top RTL model")
        if args.action == "run":
            proof["base_id"] = PROFILE.base_id
        receipt = json.dumps(proof, indent=2, sort_keys=True) + "\n"
        if args.action == "run":
            (output / "result.json").write_text(receipt)
        print(receipt, end="")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
