#!/usr/bin/env python3
"""Verify the board-pinned PCM lane with the fitted ProRes packet reader."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from replay_prores_pcm import BUILD, digest, replace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--codec", choices=("avc", "hevc"), default="hevc")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    shell = BUILD / "hawkeye-shell"
    board = shell / f"prores-{args.codec}-pcm-flat-v2"
    stamps = json.loads((board / "preparation.json").read_text())["sources"]
    healthy = shell / "two-worker-physical-flat-jtag-close-v1"
    known_reader = healthy / "prepared/codec/prores_packet_axi_read.sv"
    hashes = json.loads((healthy / "direct-source-sha256.json").read_text())["revisions"]["hawkeye_prores_av1_fit"]
    expected_reader = next(sha for path, sha in hashes.items() if path.endswith("/prepared/codec/prores_packet_axi_read.sv"))
    if digest(known_reader) != expected_reader:
        raise ValueError("The fitted ProRes packet reader changed")

    fixture_name = "joined-prores-hevc-w8-8000-guard" if args.codec == "hevc" else "joined-prores-avc-w0-10000-guard"
    previous = BUILD / "hawkeye-codec" / fixture_name / "result.json"
    original = json.loads(previous.read_text())
    staged = out / "sources"
    staged.mkdir()
    command = original["build"].copy()
    command[command.index("--Mdir") + 1] = str(out / "obj")
    argv = [item if not item.startswith("-I") else f"-I{out}" for item in command]
    sources = {}
    for index, item in enumerate(argv):
        path = Path(item)
        if path.suffix not in {".sv", ".v", ".cpp"}:
            continue
        source = board / "pcm-rtl" / path.name
        if source.is_file():
            if digest(source) != stamps[str(source.relative_to(board))]:
                raise ValueError(f"The staged PCB image source changed: {source}")
        else:
            source = path
            if digest(source) != original["sources"][str(source)]:
                raise ValueError(f"The qualified simulation harness changed: {source}")
        if source.name == known_reader.name:
            source = known_reader
        body = source.read_text()
        if source.name == "prores_memory_pcm.sv":
            for name in ("header.hex", "prefixes.hex"):
                body = body.replace(f'"pcm-rtl/{name}"', f'"{out / name}"')
            if args.codec == "avc":
                body = replace(body, ".READ_WINDOW(0)", ".READ_WINDOW(8)")
        if source.suffix == ".cpp" and args.codec == "avc":
            body = replace(body, "CodecPeriod = 10000", "CodecPeriod = 8000")
        copy = staged / source.name
        copy.write_text(body)
        argv[index] = str(copy)
        sources[str(copy)] = digest(copy)
    for name in ("avc_intra_pcm_headers.svh", "header.hex", "prefixes.hex"):
        source = board / "pcm-rtl" / name
        if source.is_file():
            if digest(source) != stamps[str(source.relative_to(board))]:
                raise ValueError(f"The staged PCM ROM changed: {source}")
            (out / name).write_bytes(source.read_bytes())

    tool = Path(argv[0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(argv, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
    _, cases, oracle, original_capture = original["replay"]
    case_path = Path(cases)
    if digest(case_path) != original["fixture_sha256"]:
        raise ValueError("The held-out replay descriptor table changed")
    first = case_path.read_text().splitlines()[0].split()
    with Path(first[1]).open("rb") as packet:
        packet.seek(int(first[2]))
        first_sha = sha256(packet.read(int(first[3]))).hexdigest()
    capture = out / Path(original_capture).name
    replay = [str(out / "obj/Vprores_lane_sim"), cases, oracle, str(capture)]
    with (out / "replay.log").open("w") as log:
        subprocess.run(replay, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    if digest(capture) != original["oracle_sha256"] or digest(capture) != digest(Path(oracle)):
        raise ValueError("The board-pinned reader substitution changed compressed output")
    decoders = {}
    decoder_commands = []
    for name, command in zip(original["decoders"], original["decoder_commands"], strict=True):
        previous_products = [item for item in command if item.endswith(".i420")]
        [raw] = previous_products
        produced = out / Path(raw).name
        decode = [str(capture) if item == original_capture else str(produced) if item == raw else item for item in command]
        with (out / f"{name}.log").open("w") as log:
            subprocess.run(decode, check=True, stdout=log, stderr=subprocess.STDOUT)
        decoders[name] = digest(produced)
        decoder_commands.append(decode)
    if decoders != original["decoders"]:
        raise ValueError("The board-pinned reader substitution changed independent reconstruction")
    frames = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
              for line in (out / "replay.log").read_text().splitlines() if "elapsed_codec_cycles=" in line]
    if len(frames) != len(case_path.read_text().splitlines()):
        raise ValueError("The staged PCM reader replay missed a picture")
    receipt = {**original, "scope": "Registered ProRes packet reader from the fitted AV1 image in the flat PCM lane model",
               "input_codec": "prores", "read_window": 8, "clock_model_mhz": {"codec": 125, "ddr": 200},
               "build": argv, "sources": sources, "replay": replay, "frames": frames, "capture_sha256": digest(capture),
               "decoders": decoders, "decoder_commands": decoder_commands, "board_source_manifest": str(board / "preparation.json"),
               "packet_reader_source": str(known_reader), "packet_reader_sha256": expected_reader,
               "compressed_fixture_sha256": digest(Path(first[1])), "first_packet_sha256": first_sha}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
