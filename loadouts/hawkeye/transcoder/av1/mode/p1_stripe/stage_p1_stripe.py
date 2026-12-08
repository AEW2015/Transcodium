#!/usr/bin/env python3
"""Stage the exact P1 q120 stripe source for synthesis and native board replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path


HERE = Path(__file__).resolve().parent
MODE = HERE.parent
AV1 = MODE.parent
HAWKEYE = AV1.parents[1]
PARENT = "05d227a761f1c699a6665f58958d925efaddd69a33fd078e8f01729eed557bf7"
PROJECT = "hawkeye_prores_av1_fit"
QSF = f"{PROJECT}.qsf"
SOURCE = "codec-rtl/prores_memory_av1_shared.sv"
LANE = "codec-rtl/prores_two_slot_lane.sv"
EXTRA = "codec-rtl/p1-stripe"
DECKS = ("fit-project", "model-project")
REPLAY = HAWKEYE / "tests/prores-lt-functional"


def sha(data):
    return sha256(data).hexdigest()


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"expected one exact staging anchor {before!r}")
    return source.replace(before, after)


def staged_codec():
    receipt = json.loads((MODE / "stripe_packet/camera-stripe-packet-result.json").read_text())["source_sha256"]
    tile = run_path(str(MODE / "buffered_borders/test_av1_camera_buffered_autoborders.py"))["codec_sources"]()
    frame = MODE / "frame"
    packet = MODE / "camera_packet"
    stripe = MODE / "stripe_prefetch"
    files = (*tile, AV1 / "prefix/av1_camera_frame_prefix.sv", AV1 / "entropy/av1_two_tile_obu.sv",
             frame / "av1_camera_nv12_source.sv", frame / "av1_camera_buffered_frame.sv",
             MODE / "packet/av1_camera_packet_prefix.sv", packet / "av1_camera_buffered_packet.sv",
             stripe / "av1_camera_stripe_reader.sv", stripe / "av1_camera_stripe_buffer.sv",
             MODE / "stripe_packet/av1_camera_stripe_packet.sv")
    sources = {}
    for path in files:
        data = path.read_bytes()
        if sha(data) != receipt[path.name]:
            raise ValueError(f"{path.name} differs from the exact q120 packet replay")
        sources[path.name] = data

    for name, instance, module in (
        ("av1_camera_buffered_frame.sv", "assemble", "av1_two_tile_obu"),
        ("av1_camera_buffered_packet.sv", "frame_encoder", "av1_camera_buffered_frame"),
        ("av1_camera_stripe_packet.sv", "packet", "av1_camera_buffered_packet"),
    ):
        text = sources[name].decode()
        top = Path(name).stem
        text = replace(text, f"module {top} (", f"module {top} #(\n    parameter int FRAME_CAPACITY = 65536\n) (")
        text = replace(text, f"    {module} {instance} (", f"    {module} #(.FRAME_CAPACITY(FRAME_CAPACITY)) {instance} (")
        if name == "av1_camera_buffered_packet.sv":
            # The first Frame OBU byte is offered only after the assembler
            # validates both tile lengths against the configured capacity.
            text = replace(text, ".start_valid(start), .start_ready(prefix_startable)",
                           ".start_valid(frame_valid && prefix_startable), .start_ready(prefix_startable)")
        if name == "av1_camera_stripe_packet.sv":
            text = replace(text, "    input logic clk, rst,", "    input logic clk, rst, abort_frame,")
            text = replace(text, "next_fill <= 16 && !frame_error;", "next_fill <= 16 && !frame_error && !abort_frame;")
        sources[name] = text.encode()
    return sources


def stage(control, output, threads):
    verify = run_path(str(REPLAY / "audit_timing.py"))["verify_sources"]
    preparation = {}
    for kind in DECKS:
        if verify(control / kind, "p1") != PARENT:
            raise ValueError("expected the 05d227 registered BAR and duplicate-check P1 parent")
        preparation[kind] = json.loads((control / kind / "preparation.json").read_text())
    common = preparation[DECKS[0]]["direct_files"]
    if any(preparation[DECKS[1]]["direct_files"].get(name) != digest for name, digest in common.items() if name != QSF):
        raise ValueError("fit and model parent sources differ")
    extras = staged_codec()
    for name in tuple(extras):
        original = f"codec-rtl/{name}"
        if original in common:
            if sha(extras.pop(name)) != common[original]:
                raise ValueError(f"conflicting active P1 module {name}")
    added = {f"{EXTRA}/{name}": source for name, source in sorted(extras.items())}
    lane = (control / DECKS[0] / LANE).read_text()
    lane = replace(lane, "    logic [1:0] phase;\n", "")
    lane = replace(lane, "stage_done, stage_done_slot, reset_context;", "stage_done, stage_done_slot;")
    lane = replace(lane, "    assign reset_context = accept && force_keyframe && descriptor_valid && phase != 0;\n", "")
    lane = replace(lane, "    assign result.keyframe = stage_status == 0 && phase == 0;", "    assign result.keyframe = result.status == FRAME_OK;")
    lane = replace(lane, "            phase <= 0;\n", "")
    lane = replace(lane, """            if (stage_done) begin
                if (stage_status == 0) phase <= phase == 2 ? 0 : phase + 1'b1;
                else busy[stage_done_slot] <= 0;
            end
            if (reset_context) phase <= 0;""",
                   "            if (stage_done && stage_status != 0) busy[stage_done_slot] <= 0;")
    lane = replace(lane, ".encoder_link, .reset_context,", ".encoder_link, .reset_context(1'b0),")
    variants = {SOURCE: (HERE / Path(SOURCE).name).read_bytes(), LANE: lane.encode(), **added}
    identity = {"parent": PARENT, "fit_threads": threads,
                "p1_stripe_sources": {name: sha(data) for name, data in variants.items()}}
    base = sha(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
    output.mkdir()
    for kind in DECKS:
        prep = preparation[kind]
        deck = output / kind
        for name, digest in prep["direct_files"].items():
            original = (control / kind / name).read_bytes()
            data = variants.get(name, original)
            if name == QSF:
                qsf = "\n".join(line for line in original.decode().splitlines()
                                if not line.startswith("set_global_assignment -name LAST_QUARTUS_VERSION ")) + "\n"
                if sha(qsf.encode()) != digest:
                    raise ValueError("stable QSF differs from its parent hash")
                qsf = replace(qsf, 'set_global_assignment -name SEARCH_PATH "."\n',
                              f'set_global_assignment -name SEARCH_PATH "."\nset_global_assignment -name SEARCH_PATH "{EXTRA}"\n')
                additions = "".join(f'set_global_assignment -name SYSTEMVERILOG_FILE "{path}"\n'
                                    for path in added if path.endswith(".sv"))
                marker = 'set_global_assignment -name SDC_FILE "codec_fit.sdc"\n'
                qsf = replace(qsf, marker, additions + marker)
                if kind == "fit-project":
                    qsf, count = re.subn(r"^set_global_assignment -name NUM_PARALLEL_PROCESSORS \d+$",
                                         f"set_global_assignment -name NUM_PARALLEL_PROCESSORS {threads}", qsf, flags=re.M)
                    if count != 1:
                        raise ValueError("parent Quartus thread setting has changed")
                data = qsf.encode()
            if name == f"{PROJECT}.sv":
                data = replace(original.decode(), PARENT, base).encode()
            target = deck / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            prep["direct_files"][name] = sha(data)
        for name, data in added.items():
            target = deck / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(data)
            prep["direct_files"][name] = sha(data)
        prep.update(expected_base_id=base, predecessor_base_id=PARENT, base_id_preimage=identity)
        (deck / "preparation.json").write_text(json.dumps(prep, indent=2) + "\n")
        if verify(deck, "p1") != base:
            raise ValueError("staged project identity differs")
    print(base)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--fit-threads", type=int, default=2)
    args = parser.parse_args()
    if args.fit_threads < 1:
        parser.error("--fit-threads must be positive")
    stage(args.control, args.output, args.fit_threads)


if __name__ == "__main__":
    main()
