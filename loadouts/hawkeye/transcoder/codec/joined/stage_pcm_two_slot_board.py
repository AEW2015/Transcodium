#!/usr/bin/env python3
"""Stage pinned ProRes-to-PCM RTL and check its split-stride host gate."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from replay_prores_pcm import BUILD, TRANSCODER, digest, replace


def stage_route(out, codec):
    receipt = BUILD / f"hawkeye-codec/prores-{codec}-two-slot-32-detail/result.json"
    replay = json.loads(receipt.read_text())
    fallback = BUILD / f"hawkeye-shell/prores-{codec}-pcm-flat-v2/pcm-rtl"
    target = out / codec
    target.mkdir()
    names = ("header.hex", "prefixes.hex", "avc_intra_pcm_headers.svh") if codec == "hevc" else (
        "avc_intra_pcm_headers.svh",)
    assets = {}
    for name in names:
        source = receipt.parent / name
        copy = target / name
        copy.write_bytes(source.read_bytes())
        assets[str(source)] = copy
    sources = {}
    exclude = {"prores_lane_sim.sv", "prores_concurrent_h2d_test_top.sv", "pcm_codec_lane_control.sv",
               "hawkeye_frame_pkg.sv"}
    for path, expected in replay["sources"].items():
        source = Path(path)
        if source.suffix not in {".sv", ".v"} or source.name in exclude:
            continue
        if digest(source) != expected:
            source = fallback / source.name
        if digest(source) != expected:
            raise ValueError(f"Qualified PCM source unavailable: {source}")
        stage = target / source.name
        body = source.read_text()
        for old, new in assets.items():
            body = body.replace(old, str(new))
        stage.write_text(body)
        sources[str(stage)] = {"sha256": digest(stage), "verified_rtl_sha256": expected}
    return {"rtl_top": "prores_pcm_persona_lane", "sources": sources, "include_directory": str(target),
            "roms": {str(path): digest(path) for path in assets.values()}, "verified_replay": str(receipt),
            "modeled_service_ms": replay["worst_arrival_to_output_ms"],
            "reader_to_fence_ms": replay["worst_reader_to_fence_ms"], "read_window": 8}


def stage_gate(out):
    gate = out / "pcm_frame_gate_two_slots.sv"
    source = (TRANSCODER / "frame_gate_two_slots.sv").read_text()
    source = replace(source, "module frame_gate_two_slots #(", "module pcm_frame_gate_two_slots #(")
    source = replace(source, "OUTPUT_BASE = 64'h00b4_0000", "OUTPUT_BASE = 64'h0100_0000")
    source = replace(source, "parameter logic [63:0] SLOT_STRIDE = 64'h0040_0000,",
                     "parameter logic [63:0] SLOT_STRIDE = 64'h0040_0000,\n"
                     "    parameter logic [63:0] OUTPUT_SLOT_STRIDE = 64'h0050_0000,")
    source = replace(source, "OUTPUT_BYTES = 64'h0001_0000", "OUTPUT_BYTES = 64'h004c_0000")
    source = replace(source, "{1'b0, OUTPUT_BASE} + (command_slot ? {1'b0, SLOT_STRIDE} : 65'd0)",
                     "{1'b0, OUTPUT_BASE} + (command_slot ? {1'b0, OUTPUT_SLOT_STRIDE} : 65'd0)")
    gate.write_text(source)

    bench = out / "pcm_frame_gate_two_slots_tb.sv"
    test = (TRANSCODER / "frame_gate_two_slots_tb.sv").read_text().replace("frame_gate_two_slots", "pcm_frame_gate_two_slots")
    test = test.replace("64'hf40000", "64'h1500000").replace("64'hb40000", "64'h1000000")
    test = replace(test, "command.output_capacity = 65536;", "command.output_capacity = 32'h4c0000;")
    test = replace(test, "report_result(9, 0, 32'd65537);", "report_result(9, 0, 32'h4c0001);")
    test = replace(test, ".SLOT_STRIDE(64'h100),", ".SLOT_STRIDE(64'h100), .OUTPUT_SLOT_STRIDE(64'h100),")
    bench.write_text(test)

    base = json.loads((BUILD / "hawkeye-integration/skip-headers/build-inputs.json").read_text())
    tool = Path(base["command"][0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    command = [str(tool), "--binary", "--timing", "--assert", "--timescale-override", "1ns/1ps",
               "--top-module", "pcm_frame_gate_two_slots_tb", "--Mdir", str(out / "obj"),
               str(TRANSCODER / "hawkeye_frame_pkg.sv"), str(gate), str(bench)]
    with (out / "gate-build.log").open("w") as log:
        subprocess.run(command, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
    replay = [str(out / "obj/Vpcm_frame_gate_two_slots_tb")]
    with (out / "gate-replay.log").open("w") as log:
        subprocess.run(replay, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
    return {"rtl_top": "pcm_frame_gate_two_slots", "source": str(gate), "sha256": digest(gate),
            "test_build": command, "test_replay": replay}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    manifest = {"routes": {codec: stage_route(out, codec) for codec in ("avc", "hevc")},
                "host_gate": stage_gate(out),
                "slots": {"parity_select": "sequence_id[0]", "input_offsets": [0, 0x400000],
                          "input_capacity": 0x3fff80, "surface_offsets": [0x800000, 0xc00000],
                          "output_offsets": [0x1000000, 0x1500000], "output_capacity": 0x4c0000,
                          "ddr_aperture": 0x3000000},
                "host_integration": ["Issue each descriptor after its compressed H2D write fence",
                                     "Match persona result and memory-write fence by full frame tag",
                                     "Release the exact frame tag only after the corresponding output fetch",
                                     "Keep both leased apertures reserved through completion backpressure",
                                     "Drain the visible slots for end of stream"]}
    (out / "stage-sources.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(out / "stage-sources.json", flush=True)


if __name__ == "__main__":
    main()
