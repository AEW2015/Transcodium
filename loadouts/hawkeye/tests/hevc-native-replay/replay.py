#!/usr/bin/env python3
"""Replay a fixed 24-picture HEVC-to-AV1 model from a prepared HawkEye profile."""

from argparse import ArgumentParser
from dataclasses import dataclass, replace
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
from runpy import run_path
import shlex
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
RECIPES = HERE.parents[1] / "quartus"
PROJECT = "hawkeye_prores_av1_fit"
COUNT = 24
DECODERS = ("libdav1d", "libaom-av1")
COMMON_BFM_FILES = ("ip_model.sv", "memory.sv", "arria10_pr_avmm_bfm.sv")
COMPILE_ASSIGNMENTS = {"VERILOG_FILE", "SYSTEMVERILOG_FILE", "SEARCH_PATH", "VERILOG_MACRO"}


@dataclass(frozen=True)
class Profile:
    recipe: str
    persona: int
    size: tuple[int, int]
    rate_hz: int
    input_name: str
    output_name: str
    board_testbench: str
    base_id: str
    recipe_sha256: str
    fixture_sha256: str
    timestamps_sha256: str


PROFILES = {
    "1080p": Profile(
        "hevc-av1-1080p-native-duplex", 2, (1920, 1080), 32, "frame-{}.hevc", "frame-{}.obu", "board_1080p_tb.sv",
        "eea59e0d9a118833d1bb0157c286fd91cedca2efecddc56251c21e78805fb996",
        "330d55a55d1225d3e0dd35dd8588eb4a9040a45c579998b46cfcd95b612875c4",
        "1414878a0c88f211363d11a1a0c234c511a9653189f6a264aaec3a7c31d15881",
        "882a11931c1efe9e50d6b22b4b537344a611e836757b5923448c66f2f10bc189",
    ),
    "uhd": Profile(
        "hevc-av1-uhd-native-single", 11, (3840, 2160), 15, "input-{}.hevc", "expected-{}.obu", "board_uhd_tb.sv",
        "b7a9f1e57013f34121b0796f88bf620163b9cc3135e1d92930d137bee8b632ed",
        "26936b79b12a2e811c5b0211b32bc126f27d4c92d9f73d0928a37bcc193a8b47",
        "79c1fb809e00107c3ab160765c20bfe6a5645864c54fac2dc8b5b55ae7682cb9",
        "0ef2f4980485a756d2ca13c16078912e0a47bb18b336ffebf58b04dde7162e96",
    ),
}
PROFILES["1080p-tx-credits"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-tx-credits",
    base_id="824c6442b40ef37a94268413a6789f112c1b4dcd80ecd0dedb80ae8d64d42c66",
    recipe_sha256="c0b68b6f2f8d9c0dfbf318319cb4ae19b12ce0c9c1e231c2d431639c46642268",
)
PROFILES["1080p-lease-address"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address",
    base_id="ec131dae933a2d20947222e800ae286153768e32725ed1ad820845f4417bf7f8",
    recipe_sha256="2282fbf1fc33fc3324e30f1c0296c5654419456dd624e93c55f008fbff549c7a",
)
PROFILES["1080p-lease-address-v3"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v3",
    base_id="251f302a2d5121c84621533adabc4b7973aa9c17c7afeaad468e495fb367a3ba",
    recipe_sha256="92f8f11c36196534c13a3ee83b85f989bb5debe3536142dbe115c2c963a039e2",
)
PROFILES["1080p-lease-address-v4"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v4",
    base_id="8cef5b05aab4d4a9affe77058cc30c32d46ca42115638f808264cbbb198e85b8",
    recipe_sha256="2c2c5a0784d4afa8e99ba44ab0c0286685b568ce0b540b4dca5372be19685b6a",
)
PROFILES["1080p-lease-address-v5"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v5",
    base_id="21c98d11756be1de8b1b052d3ac7e2f7e890de7cfddec6169c8d5167b567eecc",
    recipe_sha256="5fa6678ee59262f5ed517d2f5026ca40330bc37d52458df2f8f7e4b8d2ff132f",
)
PROFILES["1080p-lease-address-v6"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6",
    base_id="fb8e0119e7395c04b66b3f811f7496e8908ce8df28f1ce18fd900956b9d2750b",
    recipe_sha256="e155423fe6eedca16a5766ce514d30347525e86868bbe4ea93aca5221a266e73",
)
PROFILES["1080p-lease-address-v6-no-alias-regions"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6-no-alias-regions",
    base_id="3180a7c811285926b6d101347e09bedd2c8ee027a7eeffbcbada6b2af00e34cf",
    recipe_sha256="50d7f48ce9bde8bb7fa0236b757885f9bf622bb108eef7242ab29cd2321cb190",
)
PROFILES["1080p-lease-address-v6-baseline-optimizer"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6-baseline-optimizer",
    base_id="54ef40013f131a7b021f49f48f1193bfb23b93c11c9ec11c516514a87d5baf83",
    recipe_sha256="b38e042cc3d5f91fa832e04a38d8b68c1ce5ded1174cdccbc8ee0cc806491d25",
)
PROFILES["1080p-lease-address-v6-residual-pcie"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6-residual-pcie",
    base_id="770883038e6aec9a192d25bd1101297320f6c213f8bb69c3c42dd9958aba8acb",
    recipe_sha256="318d85fa8c1464834efbf2046e1e76b0dac962b49e5dfa4d3841fc5d2cc61968",
)
PROFILES["1080p-lease-address-v6-aw-link"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6-aw-link",
    base_id="bc5ca31357888f3fa1bf1dc620198a9c7a4da0cf464ed3272f2a6740f41849bf",
    recipe_sha256="4fe57a606aa4fcdb730c478e5163ad204eb0c4d8e474ea8d184bf8a7ebf14610",
)
PROFILES["1080p-lease-address-v6-aw-link-residual-placement"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement",
    base_id="b771b43af4c689eaac181b42a60f38cc2a5011602209a44bce5e2cc3cd73df7e",
    recipe_sha256="6ecf94937b2a6f17ed3b4e33eb660f318a88140900e1b4cd4d3132f2729094f4",
)
PROFILES["1080p-lease-address-v6-aw-link-residual-placement-rx29-valid"] = replace(
    PROFILES["1080p"], recipe="hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement-rx29-valid",
    base_id="ac8c2b63f770b8fa8b7d28f081a4b18bc864777b48de27f9ea6d30ba58877668",
    recipe_sha256="112f4a8c0c073f2c07d72fb1926e5df9622cbdf047471482a291fcb284cd2ac7",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def checked(path, checksum):
    require(digest(path) == checksum, f"SHA-256 differs for {path}")
    return path


def fixture_data(fixture, profile):
    manifest = json.loads(checked(fixture / "manifest.json", profile.fixture_sha256).read_bytes())
    rows = manifest["frames"]
    require(len(rows) == COUNT and manifest["persona_id"] == profile.persona and
            tuple(manifest["output_size"]) == profile.size, "fixture must contain the fixed 24 pictures")
    header = []
    packets = []
    for field, entry in (("input", profile.input_name), ("output", profile.output_name)):
        sizes = []
        for index, row in enumerate(rows):
            path = checked(fixture / entry.format(index), row[f"{field}_sha256"])
            size = row[f"{field}_bytes"]
            require(path.stat().st_size == size and 0 < size <= 65536, f"unexpected packet size at picture {index}")
            require(row["random_access"] == row["keyframe"] == (index % 3 == 0), "fixture GOP changed")
            sizes.append(str(size))
            if field == "output":
                packets.append(path.read_bytes())
        header.append(f"localparam int {field}_bytes [{COUNT}] = '{{{', '.join(sizes)}}};")
    output = b"".join(packets)
    require(sha256(output).hexdigest() == manifest["capture_sha256"], "encoded fixture capture hash differs")
    return manifest, "\n".join(header) + "\n", output


def compile_rows(qsf):
    for line in qsf.read_text().splitlines():
        tokens = shlex.split(line)
        if len(tokens) >= 4 and tokens[:2] == ["set_global_assignment", "-name"] and tokens[2] in COMPILE_ASSIGNMENTS:
            yield tuple(tokens[2:4])


def project_arguments(project, recipe, profile):
    manifest = json.loads(checked(recipe / "manifest.json", profile.recipe_sha256).read_bytes())
    require(manifest["base_id"] == profile.base_id and manifest["boot_persona_id"] == profile.persona and
            manifest["project"] == PROJECT, f"use the pinned {profile.recipe} recipe")
    template = f"{PROJECT}.qsf.in"
    template_path = recipe / template
    if template in manifest.get("shared_files", {}):
        prepare = run_path(str(RECIPES / "prepare.py"))
        common_manifest = prepare["RECIPE"] / "manifest.json"
        common = json.loads(checked(common_manifest, manifest["base_manifest_sha256"]).read_bytes())
        template_path = prepare["checked_sources"](recipe, manifest, common)[template]
    sources = manifest["source_files"]
    for name, checksum in sources.items():
        checked(template_path if name == template else project / name, checksum)
    original = list(compile_rows(template_path))
    prepared = list(compile_rows(project / f"{PROJECT}.qsf"))
    require(len(original) == len(prepared), "prepared QSF compile assignments differ")
    for (expected_kind, expected), (kind, value) in zip(original, prepared, strict=True):
        require(expected_kind == kind, "prepared QSF compile assignment order differs")
        if expected.startswith("@") and expected.endswith("@"):
            checked((project / value).resolve(), manifest["external_assets"][expected[1:-1]]["sha256"])
        else:
            require(expected == value, f"prepared QSF assignment differs for {expected}")
        if kind == "VERILOG_MACRO":
            yield "-D" + value
        elif kind == "SEARCH_PATH":
            yield "-I" + str((project / value).resolve())
        else:
            yield str((project / value).resolve())


def resolve_tool(name):
    found = shutil.which(name)
    require(found is not None, f"tool not found: {name}")
    return Path(found).resolve()


def verilator_environment(tool):
    environment = os.environ.copy()
    runtime = tool.parent.parent / "share/verilator"
    if (runtime / "include").is_dir():
        environment.setdefault("VERILATOR_ROOT", str(runtime))
        executable = tool.with_name("verilator_bin")
        if executable.is_file():
            environment.setdefault("VERILATOR_BIN", os.path.relpath(executable, environment["VERILATOR_ROOT"]))
    return environment


def run_logged(command, project, log_path, environment=None):
    with log_path.open("wb") as log:
        process = subprocess.run(command, cwd=project, env=environment, stdout=log, stderr=subprocess.STDOUT)
    require(process.returncode == 0, f"command failed with exit {process.returncode}. See {log_path}")


def run_model(project, output, fixture, recipe, header, profile, verilator, jobs):
    sources = list(project_arguments(project, recipe, profile))
    tool = resolve_tool(verilator)
    output.mkdir(parents=True)
    (output / "fixed_hevc_fixture.svh").write_text(header)
    binary = output / "obj/Vhawkeye_pio_replay_tb"
    args = [str(tool), "--binary", "-j", str(jobs), "--timing", "--assert", "-Wno-fatal",
            "--top-module", "hawkeye_pio_replay_tb", "--Mdir", str(binary.parent), "-CFLAGS", "-O2",
            f"-I{output}", *sources, *(str(HERE / "rtl" / name) for name in (*COMMON_BFM_FILES, profile.board_testbench))]
    run_logged(args, project, output / "build.log", verilator_environment(tool))
    run_logged([str(binary), f"+fixture={fixture}", f"+capture={output / 'capture.obu'}",
                f"+timeout-ns={COUNT * 90_000_000}"], project, output / "run.log")


def one_match(pattern, text):
    matches = re.findall(pattern, text, re.M)
    require(len(matches) == 1, f"expected one transcript marker matching {pattern}")
    return matches[0]


def score(transcript, capture, manifest, expected_capture, profile, ffmpeg, *, compare_timestamps=True):
    text = transcript.read_text()
    require(capture.read_bytes() == expected_capture, "native PCIe capture differs from the 24 encoded oracles")
    stats = tuple(map(int, one_match(r"^HAWKEYE_HEVC_NATIVE_DUPLEX_EXACT frames=(\d+) "
                                    r"read_tlps=(\d+) payload_posts=(\d+) transactions=(\d+)$", text)))
    require(stats[0] == COUNT, "native replay did not retire all 24 pictures")
    one_match(rf"^HEVC_DUPLEX_IDENTIFIED persona={profile.persona} ns=\d+$", text)
    occupancy = int(one_match(r"^HEVC_NATIVE_PEAK_CODEC_WRITE_CREDITS (\d+)$", text))
    require(occupancy == 16, "the production arbiter did not reach the expected occupancy")
    origin = int(one_match(r"^HEVC_DUPLEX_RELEASE_START ns=(\d+)$", text))
    release = [origin + seq * 1_000_000_000 // profile.rate_hz for seq in range(COUNT)]
    events = {}
    for name in ("UPLOADED", "FENCED", "NATIVE_EXACT"):
        rows = [tuple(map(int, row)) for row in re.findall(
            rf"^HEVC_DUPLEX_{name} sequence=(\d+) bytes=(\d+) ns=(\d+)$", text, re.M)]
        field = "input_bytes" if name == "UPLOADED" else "output_bytes"
        require([(seq, count) for seq, count, _ in rows] ==
                [(seq, row[field]) for seq, row in enumerate(manifest["frames"])],
                f"incorrect ordering or byte count in {name} events")
        events[name] = [stamp for _, _, stamp in rows]
    event_digest = sha256(json.dumps(events, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if compare_timestamps:
        require(event_digest == profile.timestamps_sha256, "the 72 modeled event timestamps differ from the reference")
    complete = events["NATIVE_EXACT"]
    for order in zip(release, *events.values(), strict=True):
        require(list(order) == sorted(order), "release, upload, fence and ACK violated their timestamp order")
    delays = [ack - due for ack, due in zip(complete, release, strict=True)]
    fps = (COUNT - 1) * 1_000_000_000 / (complete[-1] - complete[0])
    worst_delay = max(delays)
    peak_due = max(index + 1 - sum(ack <= due for ack in complete) for index, due in enumerate(release))
    require(fps >= profile.rate_hz and worst_delay <= 50_000_000 and peak_due == 1,
            "the modeled cadence or deadline missed")

    decoded = {}
    tool = resolve_tool(ffmpeg)
    for decoder in DECODERS:
        command = [str(tool), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                   "-i", str(capture), "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-f", "hash", "-"]
        checksum = subprocess.check_output(command, text=True).strip()
        require(checksum == "SHA256=" + manifest["i420_sha256"][decoder], f"I420 oracle differs for {decoder}")
        decoded[decoder] = checksum.removeprefix("SHA256=")
    return {
        "scope": "HawkEye board-top RTL with modeled native PCIe TLP and DDR",
        "persona": profile.persona,
        "output_size": profile.size,
        "pictures": COUNT,
        "scheduled_hz": profile.rate_hz,
        "fixture_manifest_sha256": profile.fixture_sha256,
        "capture_sha256": manifest["capture_sha256"],
        "independent_decoded_i420_sha256": decoded,
        "native_traffic": dict(zip(("read_tlps", "payload_posts", "transactions"), stats[1:], strict=True)),
        "timestamps_ns": events,
        "timestamps_sha256": event_digest,
        "negative_completion_quarantine": True,
        "peak_codec_write_credits": occupancy,
        "first_to_last_model_fps": fps,
        "worst_release_to_ack_ns": worst_delay,
        "peak_due": peak_due,
        "misses_50ms": 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="1080p")
    parser.add_argument("--fixture", type=Path, help="alternate location of the pinned fixture")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg with libdav1d and libaom-av1 decoders")
    modes = parser.add_subparsers(dest="mode", required=True)
    run = modes.add_parser("run", help="build and run the model, then verify and score it")
    run.add_argument("project", type=Path)
    run.add_argument("output", type=Path)
    run.add_argument("--recipe", type=Path, help="alternate location of the pinned project recipe")
    run.add_argument("--verilator", default="verilator")
    run.add_argument("--jobs", type=int, default=2)
    assess = modes.add_parser("score", help="verify an existing model transcript and capture")
    assess.add_argument("transcript", type=Path)
    assess.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        profile = PROFILES[args.profile]
        fixture_name = "uhd" if profile.size == (3840, 2160) else "1080p"
        fixture = (args.fixture or HERE / "fixture" / fixture_name).resolve()
        manifest, header, expected_capture = fixture_data(fixture, profile)
        if args.mode == "run":
            require(args.jobs >= 1, "--jobs must be positive")
            output = args.output.resolve()
            recipe = (args.recipe or RECIPES / profile.recipe).resolve()
            run_model(args.project.resolve(), output, fixture, recipe, header, profile, args.verilator, args.jobs)
            args.transcript, args.capture = output / "run.log", output / "capture.obu"
        proof = score(args.transcript.resolve(), args.capture.resolve(), manifest, expected_capture, profile, args.ffmpeg)
        if args.mode == "run":
            proof["base_id"] = profile.base_id
            proof["bfm_sha256"] = {name: digest(HERE / "rtl" / name)
                                   for name in (*COMMON_BFM_FILES, profile.board_testbench)}
        receipt = json.dumps(proof, indent=2, sort_keys=True) + "\n"
        if args.mode == "run":
            (output / "result.json").write_text(receipt)
        print(receipt, end="")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
