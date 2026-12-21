#!/usr/bin/env python3
"""Verify banked native 1440p AVC input against the exact joined replay."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from replay_av1_1440 import FFMPEG, digest, edit
from replay_hevc_geometry import BUILD


def bank_writer(source):
    source = edit(source, "    logic [255:0] band [OVERLAP_BANDS ? 2 : 1][BandLines];", """    localparam int BankAddressBits = LineBits + int'(OVERLAP_BANDS);
    localparam int BankDepth = OVERLAP_BANDS ? 2 * (1 << LineBits) : BandLines;
    logic [BankAddressBits-1:0] band_write_address, band_read_address;
    logic read_band;""")
    source = edit(source, """    always_ff @(posedge clk) begin
        if (pixel_fire)
            band[OVERLAP_BANDS ? fill_bank : 0][fill_line][{fill_lane, 3'd0}+:8] <= pixel;
        if (flush_band && !sending && pending_b < 8)
            wdata <= band[OVERLAP_BANDS ? flush_bank : 0][flush_line];
    end
""", """    // Each byte lane has independent data and enable with shared addresses.
    // The high address bit selects alternating bands when filling and flushing
    // overlap. Each synchronous line read launches on the original AW/W edge.
    assign band_write_address = BankAddressBits'({fill_bank, fill_line});
    assign band_read_address = BankAddressBits'({flush_bank, flush_line});
    assign read_band = !rst && flush_band && !sending && pending_b < 8;
    for (genvar lane = 0; lane < 32; lane++) begin : band_lane
        (* ramstyle = "M20K, no_rw_check" *) logic [7:0] mem [0:BankDepth-1];
        logic [7:0] read_byte;
        always_ff @(posedge clk) begin
            if (pixel_fire && fill_lane == 5'(lane))
                mem[band_write_address] <= pixel;
            if (read_band)
                read_byte <= mem[band_read_address];
        end
        assign wdata[8*lane +: 8] = read_byte;
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) !(pixel_fire && read_band) || (OVERLAP_BANDS && fill_bank != flush_bank));
    cover property (@(posedge clk) pixel_fire && read_band);
`endif
""")
    return edit(source, "            if (flush_band && !sending && pending_b < 8) begin", "            if (read_band) begin")


def stage(out, original):
    snapshot = out / "sources"
    snapshot.mkdir()
    board_sources = original["sources"]
    command = original["build"].copy()
    command[command.index("--Mdir") + 1] = str(out / "obj")
    header = next(Path(path) for path in board_sources if path.endswith("/avc_intra_pcm_headers.svh"))
    command = [f"-I{snapshot}" if arg == f"-I{header.parent}" else arg for arg in command]
    if digest(header) != board_sources[str(header)]:
        raise ValueError("The 1440p AVC header changed")
    (snapshot / header.name).write_bytes(header.read_bytes())
    (out / header.name).write_bytes(header.read_bytes())
    sources = {str(snapshot / header.name): digest(header)}
    for index, arg in enumerate(command):
        path = Path(arg)
        if path.suffix not in {".sv", ".v", ".cpp"}:
            continue
        if digest(path) != board_sources[str(path)]:
            raise ValueError(f"Qualified 1440p model source changed: {path}")
        copy = snapshot / path.name
        source = path.read_text()
        if path.name == "avc_pcm_nv12_packet.sv":
            source = bank_writer(source)
        if path.name == "av1_dc_gop1440.sv":
            rom = path.with_name("rect-dc-q60.hex")
            expected = json.loads(path.with_name("result.json").read_text())["stage_sources"][str(rom)]
            if digest(rom) != expected:
                raise ValueError("The 1440p AV1 rectangle LUT changed")
            copied_rom = snapshot / rom.name
            copied_rom.write_bytes(rom.read_bytes())
            (snapshot / "result.json").write_text(json.dumps({"stage_sources": {str(copied_rom): expected}}) + "\n")
            source = edit(source, str(rom), str(copied_rom))
            sources[str(copied_rom)] = expected
        copy.write_text(source)
        command[index] = str(copy)
        sources[str(copy)] = digest(copy)
    return command, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    baseline = BUILD / "joined-avc-av1-1440-w4-overlap-bands/result.json"
    original = json.loads(baseline.read_text())
    out = args.output.resolve()
    out.mkdir(parents=True)
    command, sources = stage(out, original)
    tool = Path(command[0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    capture = out / "capture.obu"
    _, cases, oracle, _ = original["replay"]
    if digest(Path(oracle)) != original["oracle_sha256"]:
        raise ValueError("Qualified 1440p AV1 oracle changed")
    replay = [str(out / "obj/Vprores_lane_sim"), cases, oracle, str(capture)]
    trace = out / "replay.log"
    with trace.open("w") as log:
        subprocess.run(replay, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    if digest(capture) != original["capture_sha256"]:
        raise ValueError("Banked band RAM changed native 1440p output")
    decoders = {}
    for decoder, expected in original["decoders"].items():
        planes = out / f"{decoder}.i420"
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                        "-i", str(capture), "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(planes)],
                       check=True)
        decoders[decoder] = digest(planes)
        if decoders[decoder] != expected:
            raise ValueError(f"Banked band RAM changed reconstruction in {decoder}")
    lines = trace.read_text().splitlines()
    frames = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)} for line in lines
              if line.startswith("avc_") and "elapsed_codec_cycles=" in line]
    faults = [line for line in lines if "_FAULT_PASS" in line]
    if frames[:6] != original["frames"] or faults != original["fault_checks"]:
        raise ValueError("Banked band replay changed accepted transactions or error recovery")
    receipt = {**original, "scope": "Native 1440p AVC I_PCM to AV1 with explicit overlapping M20K byte banks",
               "build": command, "replay": replay, "sources": sources, "capture_sha256": digest(capture),
               "decoders": decoders, "board_staging": "source-only", "baseline_sha256": digest(baseline),
               "band_memory": {"lanes": 32, "valid_words_per_band": 1920, "addressed_words_per_lane": 4096,
                               "word_bits": 8, "synthesis_inference_checked": False},
               "trace_sha256": digest(trace)}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
