#!/usr/bin/env python3
"""Profile an isolated double-buffered band cut from the physical 1080p AVC snapshot."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from replay_prores_pcm import BUILD, FFMPEG, digest, replace


CASE_TABLE_SHA256 = "50fce273c87afe4a3e75ea59b160589694808e5bf29deb89019c07d5e97aa5d7"


def overlap(source):
    source = replace(source, "    localparam int BandLines = 1440;\n    logic read_band;",
                     """    localparam int BandDepth = 4096;
    logic fill_bank, flush_bank, read_band;
    wire final_band_sample = sample_index == 383 && mb_col == 119;""")
    source = replace(source, "    assign pixel_ready = !rst && state == RUN && !flush_band;",
                     """    // The previous band only blocks the last sample of the active band,
    // which is the edge transferring ownership to the DDR writer.
    assign pixel_ready = !rst && state == RUN && (!flush_band || !final_band_sample);""")
    source = replace(source, "    // synchronous line read on the same clock as the DDR write address.",
                     """    // synchronous line read on the same clock as the DDR write address.
    // The high address bit keeps the reader and writer in separate bands.""")
    source = replace(source, "mem [0:BandLines-1]", "mem [0:BandDepth-1]")
    source = replace(source, "mem[fill_line] <= pixel;", "mem[{fill_bank, fill_line}] <= pixel;")
    source = replace(source, "read_byte <= mem[flush_line];", "read_byte <= mem[{flush_bank, flush_line}];")
    source = replace(source, "    assert property (@(posedge clk) !(pixel_fire && read_band));",
                     """    assert property (@(posedge clk) !(pixel_fire && read_band) || fill_bank != flush_bank);
    assert property (@(posedge clk) !(pixel_fire && final_band_sample && flush_band));""")
    source = replace(source, "                mb_row <= 0;\n                sample_index <= 0;",
                     """                mb_row <= 0;
                fill_bank <= 0;
                flush_bank <= 0;
                sample_index <= 0;""")
    return replace(source, "                        flush_band <= 1;",
                   """                        flush_band <= 1;
                        flush_bank <= fill_bank;
                        fill_bank <= !fill_bank;""")


def extra_read_credit(name, source):
    if name == "prores_memory_arbiter.sv":
        source = replace(source, "module prores_memory_arbiter (", """module prores_memory_arbiter #(
    parameter logic [1:0] DECODER_READ_CREDITS = 2'd1
) (""")
        return replace(source, "decoder.arvalid && read_count[0] < 1",
                       "decoder.arvalid && read_count[0] < DECODER_READ_CREDITS")
    return replace(source, "    prores_memory_arbiter bus (",
                   "    prores_memory_arbiter #(.DECODER_READ_CREDITS(2'd2)) bus (")


def instrumentation(source):
    source = replace(source, "        const auto old_writes = write_beats;",
                     "        const auto old_writes = write_beats;\n        first_hd_read.reset();")
    source = replace(source, "        const uint64_t completion = codec_cycles;",
                     """        const uint64_t completion = codec_cycles;
        check(first_hd_read && *first_hd_read >= arrival && *first_hd_read <= completion,
              "missing accepted HD read for " + frame.name);""")
    source = replace(source, '                  << " elapsed_codec_cycles=" << completion - arrival',
                     '''                  << " first_hd_read_cycles=" << *first_hd_read - arrival
                  << " elapsed_codec_cycles=" << completion - arrival''')
    source = replace(source, "    std::optional<WriteBeat> w;",
                     "    std::optional<WriteBeat> w;\n    std::optional<uint64_t> first_hd_read;")
    return replace(source, """        if (dut.arvalid && dut.arready)
            reads.push_back({{offset(dut.araddr, dut.arlen + 1), dut.arid}, unsigned(dut.arlen) + 1,
                             memory_cycles + 60});""",
                   """        if (dut.arvalid && dut.arready) {
            const uint64_t address = offset(dut.araddr, dut.arlen + 1);
            if (!first_hd_read && address >= HdOffset && address < HdOffset + HdSize)
                first_hd_read = codec_cycles;
            reads.push_back({{address, dut.arid}, unsigned(dut.arlen) + 1, memory_cycles + 60});
        }""")


def run(arguments):
    board = BUILD / "hawkeye-shell/avc-av1-diagnostic-banked-v2"
    manifest_path = board / "preparation.json"
    manifest = json.loads(manifest_path.read_text())
    baseline_path = Path(manifest["qualified_model_path"])
    if digest(baseline_path) != manifest["route_replay_receipt_sha256"]:
        raise ValueError("physical route no longer matches the recorded exact model")
    baseline = json.loads(baseline_path.read_text())
    output = arguments.output.resolve()
    snapshot = output / "sources"
    snapshot.mkdir(parents=True)
    command = baseline["build"].copy()
    command[command.index("--Mdir") + 1] = str(output / "obj")
    command[command.index("-j") + 1] = str(arguments.jobs)
    command = [f"-I{snapshot}" if arg.startswith("-I") else arg for arg in command]
    rom = board / "route-rtl/avc_intra_pcm_headers.svh"
    rom_target = snapshot / rom.name
    rom_target.write_bytes(rom.read_bytes())
    if digest(rom_target) != manifest["sources"][str(rom.relative_to(board))]:
        raise ValueError(f"physical ROM changed: {rom}")
    staged = {str(rom_target): digest(rom_target)}
    for index, arg in enumerate(command):
        path = Path(arg)
        if path.suffix not in {".sv", ".v", ".cpp"}:
            continue
        physical = board / "route-rtl" / path.name
        source = physical if physical.is_file() else path
        if (digest(source) != baseline["sources"][arg] or
                (physical.is_file() and digest(source) != manifest["sources"][str(physical.relative_to(board))])):
            raise ValueError(f"physical replay dependency changed: {source}")
        target = snapshot / source.name
        source_text = source.read_text()
        if source.name == "avc_pcm_nv12_packet.sv" and not arguments.baseline:
            source_text = overlap(source_text)
        if arguments.read_credits == 2 and source.name in ("prores_memory_arbiter.sv", "avc_memory_nv12.sv"):
            source_text = extra_read_credit(source.name, source_text)
        if source.name == "prores_lane_sim.cpp":
            source_text = instrumentation(source_text)
        target.write_text(source_text)
        staged[str(target)] = digest(target)
        command[index] = str(target)
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(Path(command[0]).parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (output / "build.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    _, cases, oracle, _ = baseline["replay"]
    capture = output / "capture.obu"
    replay = [str(output / "obj/Vprores_lane_sim"), cases, oracle, str(capture)]
    if digest(Path(cases)) != CASE_TABLE_SHA256:
        raise ValueError("the seven-picture and two-fault fixture table changed")
    inputs, surface_assets = {}, {}
    surfaces = set()
    for row in Path(cases).read_text().splitlines():
        _, packet, _, length, surface, offset, size = row.split()
        packet = Path(packet)
        if packet.stat().st_size != int(length):
            raise ValueError(f"unexpected compressed packet extent {packet}")
        if int(size):
            if surface not in surface_assets:
                surface_assets[surface] = digest(Path(surface))
                if surface_assets[surface] != baseline["scaled_nv12_sha256"]:
                    raise ValueError(f"independent NV12 oracle changed: {surface}")
            with Path(surface).open("rb") as raw:
                raw.seek(int(offset))
                picture = raw.read(3110400)
            if len(picture) != 3110400:
                raise ValueError(f"short NV12 reference for {packet}")
            surfaces.add(sha256(picture).hexdigest())
        inputs[str(packet)] = digest(packet)
    if len(surfaces) < 2 or digest(Path(oracle)) != baseline["oracle_sha256"]:
        raise ValueError("stored baselines do not establish byte-exact differing images")
    trace = output / "replay.log"
    with trace.open("w") as log:
        subprocess.run(replay, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    if digest(capture) != baseline["capture_sha256"]:
        raise ValueError("AVC overlap changed emitted AV1 bytes")
    lines = trace.read_text().splitlines()
    frames = [{name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line)}
              for line in lines if "elapsed_codec_cycles=" in line]
    faults = [line for line in lines if "provisional_write_beats=" in line]
    if len(frames) != 7 or faults != baseline["rejection_trace"]:
        raise ValueError("accepted or rejected AVC coverage differs from the physical replay")
    if arguments.baseline and arguments.read_credits == 1 and [frame["elapsed_codec_cycles"] for frame in frames] != baseline["modeled_cycles"]:
        raise ValueError("instrumented single-band model changed exact service cycle counts")
    decoders = {}
    decoder_commands = []
    for decoder, expected in baseline["decoders"].items():
        raw = output / (decoder + ".i420")
        decode = [str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                  "-i", str(capture), "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(raw)]
        with (output / (decoder + ".log")).open("w") as log:
            subprocess.run(decode, stdout=log, stderr=subprocess.STDOUT, check=True)
        decoders[decoder] = digest(raw)
        decoder_commands.append(decode)
        if decoders[decoder] != expected:
            raise ValueError(f"{decoder} changed reconstructed pictures")
    receipt = {
        "scope": "physical 1080p AVC IDR I_PCM to AV1 RTL sources over modeled DDR",
        "overlap_bands": not arguments.baseline, "decoder_read_credits": arguments.read_credits,
        "routed_timing_verified": False,
        "physical_mapping_verified": False,
        "clock_model_mhz": baseline["clock_model_mhz"], "ddr_delay_ns": baseline["ddr_delay_ns"],
        "baseline_modeled_total_cycles": baseline["modeled_cycles"],
        "frames": frames, "fault_checks": faults,
        "distinct_decoded_surfaces": sorted(surfaces),
        "capture_sha256": digest(capture), "decoders": decoders, "source_hashes": staged,
        "case_table_sha256": CASE_TABLE_SHA256, "input_fixture_sha256": inputs,
        "surface_asset_sha256": surface_assets, "trace_sha256": digest(trace),
        "build": command, "replay": replay, "decoder_commands": decoder_commands,
        "physical_manifest_sha256": digest(manifest_path), "baseline_receipt_sha256": digest(baseline_path),
    }
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "result.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--read-credits", type=int, choices=(1, 2), default=1)
    run(parser.parse_args())
