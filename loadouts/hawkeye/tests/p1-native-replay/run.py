#!/usr/bin/env python3
"""Replay the fixed 24-picture P1 native ProRes-to-AV1 model."""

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
PROFILE = SimpleNamespace(
    recipe="prores-av1-1080p-native-pio-offer",
    persona=1,
    base_id="2081e0f77e4183bfd5f44260dc8d916be235f99d89643107c08e51c77e92b46c",
    recipe_sha256="b38ac23698d264d015bcdded398956f1df8b915cd6bc96cb51d1076a46159921",
)
PROFILES = {
    "pio-offer": PROFILE,
    "read-head": SimpleNamespace(
        recipe="prores-av1-1080p-native-read-head",
        persona=1,
        base_id="8661ff3474555a397f81fc1bf3df356541df10ebaf1b7ce1643765285ef77aa4",
        recipe_sha256="5adc37dbd5d5824501fb917b39cd90f1cdf802495091961c03162f3af8035972",
    ),
    "link-pio-v2": SimpleNamespace(
        recipe="prores-av1-1080p-native-link-pio-v2",
        persona=1,
        base_id="d5298300d89fd4b1820f9d1c4a6e29860074ed6eb7a5eec6268ee7b0013c0799",
        recipe_sha256="f9f52781bda6f582eb6d05979b031bb783429efddb56e5c0f6f5b48040a761b0",
    ),
    "bar-write-id-v3": SimpleNamespace(
        recipe="prores-av1-1080p-native-bar-write-id-v3",
        persona=1,
        base_id="1b13e4d847a9d3279f83f37d1a2c37e8f95f995b6cd0e44b3e9d7245b573cf90",
        recipe_sha256="46642d50698653179905f17f28b492154044cd946f30eb6edad504f3a9ebf033",
    ),
    "readback-verify-v4": SimpleNamespace(
        recipe="prores-av1-1080p-native-readback-verify-v4",
        persona=1,
        base_id="c650eafa11e9ff9d44c3bddd1d190ed2f429617343d272ee723ebe91801ebc5a",
        recipe_sha256="18d2874e3ef25ae1d2d6f4140b3c5bce0f1eb82288bb10d22d5e21ba660099a3",
    ),
    "write-admission-v5": SimpleNamespace(
        recipe="prores-av1-1080p-native-write-admission-v5",
        persona=1,
        base_id="a86424d6110a50a560b67609bc09d16bd9a4ccbb831a997559cd15c7c2260de4",
        recipe_sha256="5f22bc31439f8abcda48a71c9768b6fd8762b2153a8ff5d87b831a4e6c630327",
    ),
    "write-range-v6": SimpleNamespace(
        recipe="prores-av1-1080p-native-write-range-v6",
        persona=1,
        base_id="9415647db451a29198114993ef3ace045db24ff429e7e00c9d2ac1a9aa758dab",
        recipe_sha256="a5f38a496fddfb2db9c1a80e0f099e687821a04a06fe79744534e31e2544d5b0",
    ),
}
FIXTURE_SHA256 = "bef5ec999a31ca4914abf542a5ea31cab10334b4877d95bcddf25d0febd9d88c"
TIMESTAMPS_SHA256 = "18fdf94a7d76d5c3dc5ace297b37e831ccbf782b2dee585e8ee94ec482660847"
GROUP, COUNT, PERIOD_NS = 6, 24, 25_000_000
HELPER = runpy.run_path(str(SHARED / "replay.py"))
checked = HELPER["checked"]
require = HELPER["require"]


def fixture_data(fixture):
    manifest = json.loads(checked(HERE / "fixture-manifest.json", FIXTURE_SHA256).read_bytes())
    frames = manifest["frames"]
    require(len(frames) == COUNT and frames == frames[:GROUP] * (COUNT // GROUP), "expected four identical groups")
    base_outputs, header = [], []
    for field, suffix in (("input", "prores"), ("output", "obu")):
        for index, row in enumerate(frames[:GROUP]):
            path = checked(fixture / f"frame-{index}.{suffix}", row[f"{field}_sha256"])
            require(path.stat().st_size == row[f"{field}_bytes"], f"fixture extent differs for {path.name}")
            if field == "output":
                base_outputs.append(path.read_bytes())
        sizes = ", ".join(str(frame[f"{field}_bytes"]) for frame in frames)
        header.append(f"localparam int {field}_bytes [{COUNT}] = '{{{sizes}}};")
    capture = b"".join(base_outputs) * (COUNT // GROUP)
    require(sha256(capture).hexdigest() == manifest["capture_sha256"], "combined AV1 oracle hash differs")
    return manifest, capture, "\n".join(header) + "\n"


def build_model(args, fixture, header, profile=PROFILE):
    project, output = args.project.resolve(), args.output.resolve()
    tool = HELPER["resolve_tool"](args.verilator)
    sources = list(HELPER["project_arguments"](project, args.recipe.resolve(), profile))
    require(args.jobs >= 1, "--jobs must be positive")
    output.mkdir(parents=True)
    (output / "fixed_hevc_fixture.svh").write_text(header)
    binary = output / "obj/Vhawkeye_pio_replay_tb"
    mode = ["--lint-only"] if args.action == "lint" else [
        "--binary", "-j", str(args.jobs), "--Mdir", str(binary.parent), "-CFLAGS", "-O2"]
    command = [str(tool), *mode, "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb",
               f"-I{output}", *sources, str(SHARED / "rtl/ip_model.sv"), str(SHARED / "rtl/arria10_pr_avmm_bfm.sv"),
               str(SHARED / "rtl/memory.sv"), str(HERE / "rtl/board_tb.sv")]
    HELPER["run_logged"](command, project, output / "build.log", HELPER["verilator_environment"](tool))
    if args.action == "lint":
        return
    model_fixture = output / "fixture"
    model_fixture.mkdir()
    for index in range(COUNT):
        for suffix in ("prores", "obu"):
            (model_fixture / f"frame-{index}.{suffix}").symlink_to(fixture / f"frame-{index % GROUP}.{suffix}")
    args.trace, args.capture = output / "run.log", output / "capture.obu"
    run = [str(binary), f"+fixture={model_fixture}", f"+capture={args.capture}", f"+pace-ns={PERIOD_NS}",
           "+timeout-ns=750000000"]
    HELPER["run_logged"](run, project, args.trace)


def score(trace, capture, manifest, expected, ffmpeg):
    require(capture.read_bytes() == expected, "encoded PCIe capture differs from the 24 AV1 oracles")
    text = trace.read_text()
    one_match = HELPER["one_match"]
    one_match(r"^PRORES_DUPLEX_IDENTIFIED persona=1 ns=\d+$", text)
    origin = int(one_match(r"^PRORES_DUPLEX_RELEASE_START ns=(\d+)$", text))
    totals = tuple(map(int, one_match(r"^HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames=(\d+) read_tlps=(\d+) "
                                      r"payload_posts=(\d+) transactions=(\d+)$", text)))
    require(totals == (24, 486644, 3372, 233177), "native transport counters differ")
    require(one_match(r"^PRORES_NATIVE_PEAK_CODEC_WRITE_CREDITS (\d+)$", text) == "8",
            "native codec write occupancy differs")
    accepted = [int(seq) for seq in re.findall(r"^PRORES_DUPLEX_DESCRIPTOR_ACCEPTED sequence=(\d+) ns=\d+$", text, re.M)]
    require(accepted == list(range(COUNT)), "descriptor acceptance order differs")
    events = {}
    for marker in ("UPLOADED", "FENCED", "NATIVE_EXACT"):
        rows = [tuple(map(int, row)) for row in re.findall(
            rf"^PRORES_DUPLEX_{marker} sequence=(\d+) bytes=(\d+) ns=(\d+)$", text, re.M)]
        field = "input_bytes" if marker == "UPLOADED" else "output_bytes"
        require([(seq, size) for seq, size, _ in rows] ==
                [(seq, row[field]) for seq, row in enumerate(manifest["frames"])], f"tag or size differs at {marker}")
        events[marker] = [stamp for _, _, stamp in rows]
    timings = sha256(json.dumps(events, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(timings == TIMESTAMPS_SHA256, "the 72 release/fence model timestamps differ")
    releases = [origin + index * PERIOD_NS for index in range(COUNT)]
    for release, upload, fence, ack in zip(releases, *events.values(), strict=True):
        require(release <= upload < fence < ack, "release, upload, fence and ACK were out of order")
    complete = events["NATIVE_EXACT"]
    delays = [ack - due for ack, due in zip(complete, releases, strict=True)]
    backlog = [index + 1 - sum(ack <= due for ack in complete) for index, due in enumerate(releases)]
    same_phase_gaps = [complete[index + GROUP] - complete[index] for index in range(COUNT - GROUP)]
    require(max(backlog) == 2 and max(delays) <= 50_000_000, "modeled deadline or bounded ownership changed")
    independent = {}
    ffmpeg = HELPER["resolve_tool"](ffmpeg)
    for decoder, oracle in manifest["decoder_hashes"].items():
        command = [str(ffmpeg), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                   "-i", str(capture), "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-f", "hash", "-"]
        require(subprocess.check_output(command, text=True).strip() == "SHA256=" + oracle,
                f"decoded I420 differs for {decoder}")
        independent[decoder] = oracle
    return {
        "scope": "P1 board-top RTL with modeled native PCIe TLP and DDR",
        "pictures": COUNT,
        "release_hz": 40,
        "capture_sha256": manifest["capture_sha256"],
        "fixture_manifest_sha256": FIXTURE_SHA256,
        "independent_decoders": independent,
        "timestamps_sha256": timings,
        "timestamps_ns": events,
        "first_to_last_fps": (COUNT - 1) * 1_000_000_000 / (complete[-1] - complete[0]),
        "same_phase_throughput_fps": len(same_phase_gaps) * GROUP * 1_000_000_000 / sum(same_phase_gaps),
        "worst_release_to_host_ns": max(delays),
        "misses_50ms": sum(delay > 50_000_000 for delay in delays),
        "lateness_beyond_40hz_period": sum(delay > PERIOD_NS for delay in delays),
        "peak_due_unacked": max(backlog),
        "quarantine_and_release_guards": True,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True, help="directory with the six pinned ProRes/AV1 pairs")
    parser.add_argument("--profile", choices=PROFILES, default="pio-offer")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("run", "lint"):
        command = sub.add_parser(action)
        command.add_argument("project", type=Path)
        command.add_argument("output", type=Path)
        command.add_argument("--recipe", type=Path)
        command.add_argument("--verilator", default="verilator")
        command.add_argument("--jobs", type=int, default=1)
    assess = sub.add_parser("score")
    assess.add_argument("trace", type=Path)
    assess.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        profile = PROFILES[args.profile]
        fixture = args.fixture.resolve()
        manifest, expected, header = fixture_data(fixture)
        if args.action != "score":
            if args.recipe is None:
                args.recipe = HERE.parents[1] / "quartus" / profile.recipe
            build_model(args, fixture, header, profile)
            if args.action == "lint":
                print(args.output / "build.log")
                return
        proof = score(args.trace, args.capture, manifest, expected, args.ffmpeg)
        if args.action == "run":
            proof["base_id"] = profile.base_id
        report = json.dumps(proof, indent=2, sort_keys=True) + "\n"
        if args.action == "run":
            (args.output / "result.json").write_text(report)
        print(report, end="")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
