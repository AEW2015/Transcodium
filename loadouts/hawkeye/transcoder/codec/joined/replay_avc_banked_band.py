#!/usr/bin/env python3
"""Verify the 1080p AVC board snapshots with byte-banked band RAM."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from replay_prores_pcm import BUILD, FFMPEG, digest, replace


def banked_writer(source):
    source = replace(source, "    logic [255:0] band [1440];",
                     "    localparam int BandLines = 1440;\n    logic read_band;")
    source = replace(source, """    always_ff @(posedge clk) begin
        if (pixel_fire)
            band[fill_line][{fill_lane, 3'd0}+:8] <= pixel;
        if (flush_band && !sending && pending_b < 8)
            wdata <= band[flush_line];
    end
""", """    // One synchronous read/write memory per constant byte lane. No
    // contents reset or read register reset. A full band launches one
    // synchronous line read on the same clock as the DDR write address.
    assign read_band = !rst && flush_band && !sending && pending_b < 8;
    for (genvar lane = 0; lane < 32; lane++) begin : band_lane
        (* ramstyle = "M20K, no_rw_check" *) logic [7:0] mem [0:BandLines-1];
        logic [7:0] read_byte;
        always_ff @(posedge clk) begin
            if (pixel_fire && fill_lane == 5'(lane))
                mem[fill_line] <= pixel;
            if (read_band)
                read_byte <= mem[flush_line];
        end
        assign wdata[8*lane +: 8] = read_byte;
    end

`ifndef SYNTHESIS
    // A decoder error can discard an incomplete band. It cannot launch a
    // DDR write until every sample in that band has been filled.
    assert property (@(posedge clk) !(pixel_fire && read_band));
`endif
""")
    return replace(source, "            if (flush_band && !sending && pending_b < 8) begin",
                   "            if (read_band) begin")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--output-codec", choices=("av1", "avc", "hevc"), default="av1")
    args = parser.parse_args()
    codec = args.output_codec
    out = args.output.resolve()
    out.mkdir(parents=True)
    staged = out / "sources"
    staged.mkdir()
    board_name = "avc-av1-diagnostic-flat-v1" if codec == "av1" else f"avc-{codec}-pcm-flat-v1"
    board = BUILD / "hawkeye-shell" / board_name
    board_manifest = board / "preparation.json"
    preparation = json.loads(board_manifest.read_text())
    board_sources = preparation["sources"]
    archive = BUILD / "hawkeye-codec" / f"joined-avc-{codec}-125/result.json"
    if digest(archive) != preparation["route_replay_receipt_sha256"]:
        raise ValueError("The original replay no longer matches the board preparation")
    original = json.loads(archive.read_text())
    command = original["build"].copy()
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command = [f"-I{out}" if arg.startswith("-I") else arg for arg in command]
    sources = {}
    rom_names = ["avc_intra_pcm_headers.svh"]
    if codec == "hevc":
        rom_names += ["header.hex", "prefixes.hex"]
    assets = {}
    for name in rom_names:
        source = board / "route-rtl" / name
        if digest(source) != board_sources[str(source.relative_to(board))]:
            raise ValueError(f"The board ROM changed: {source}")
        target = out / name
        target.write_bytes(source.read_bytes())
        assets[str(target)] = digest(target)
    for index, item in enumerate(command):
        path = Path(item)
        if path.suffix not in {".v", ".sv", ".cpp"}:
            continue
        board_source = board / "route-rtl" / path.name
        if board_source.is_file():
            path = board_source
            expected = board_sources[str(path.relative_to(board))]
        else:
            expected = original["sources"][str(path)]
        if digest(path) != expected:
            raise ValueError(f"Pinned AVC lane source changed: {path}")
        copied = staged / path.name
        text = path.read_text()
        if codec == "hevc" and path.name == "prores_memory_pcm.sv":
            for name in ("header.hex", "prefixes.hex"):
                text = replace(text, f'"route-rtl/{name}"', f'"{out / name}"')
        copied.write_text(banked_writer(text) if path.name == "avc_pcm_nv12_packet.sv" else text)
        command[index] = str(copied)
        sources[str(copied)] = digest(copied)

    tool = Path(command[0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
    _, cases, oracle, previous_capture = original["replay"]
    if codec != "av1" and digest(Path(cases)) != original["fixture_sha256"]:
        raise ValueError("The pinned PCM fixture table changed")
    capture = out / Path(previous_capture).name
    replay = [str(out / "obj/Vprores_lane_sim"), cases, oracle, str(capture)]
    trace = out / "replay.log"
    with trace.open("w") as log:
        subprocess.run(replay, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    if digest(capture) != digest(Path(oracle)) or digest(capture) != original["capture_sha256"]:
        raise ValueError("Banked AVC band buffering changed the encoded output bytes")
    decoders = {}
    decoder_commands = []
    baseline_decoders = original.get("decoder_commands", [])
    for index, (decoder, expected) in enumerate(original["decoders"].items()):
        raw = out / f"{decoder}.i420"
        if codec == "av1":
            decode = [str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                      "-i", str(capture), "-pix_fmt", "yuv420p", "-f", "rawvideo", str(raw)]
        else:
            decode = [str(capture) if arg == previous_capture else str(raw) if arg.endswith(".i420") else arg
                      for arg in baseline_decoders[index]]
        with (out / f"{decoder}.log").open("w") as log:
            subprocess.run(decode, check=True, stdout=log, stderr=subprocess.STDOUT)
        decoder_commands.append(decode)
        decoders[decoder] = digest(raw)
        if decoders[decoder] != expected:
            raise ValueError(f"Banked AVC buffering changed reconstruction in {decoder}")
    lines = trace.read_text().splitlines()
    successes = [line for line in lines if "elapsed_codec_cycles=" in line]
    rejected = [line for line in lines if "provisional_write_beats=" in line]
    if codec == "av1" and (len(successes) != 7 or len(rejected) != 2):
        raise ValueError("The banked AVC replay did not exercise its accepted and rejected jobs")
    pcm_frames = {}
    if codec != "av1":
        frames = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)} for line in successes]
        if frames != original["frames"]:
            raise ValueError("Banked AVC buffering changed the PCM transactions or cycle counts")
        pcm_frames = {"frames": frames}
    receipt = {**original, **pcm_frames, "scope": f"Board-pinned AVC-to-{codec.upper()} with synchronous byte-bank memory",
               "band_memory": {"byte_banks": 32, "depth_per_bank": 1440, "bits_per_bank_word": 8,
                               "synthesis_inference_checked": False},
               "oracle_sha256": digest(Path(oracle)), "build": command, "sources": sources, "replay": replay,
               "assets": assets, "decoder_commands": decoder_commands,
               "trace_sha256": digest(trace), "modeled_cycles": [int(re.search(r"elapsed_codec_cycles=(\d+)", line)[1])
                                                                  for line in successes],
               "rejection_trace": rejected, "board_preparation_sha256": digest(board_manifest)}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
