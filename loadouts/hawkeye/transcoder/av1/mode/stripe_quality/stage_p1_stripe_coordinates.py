#!/usr/bin/env python3
"""Stage the P1 tile-to-stripe coordinate interface from the verified q118 deck."""

from argparse import ArgumentParser
import json
from pathlib import Path

from p1_q118_sixty import BASE
from stage_p1_wide_av1 import canonical, paired_sources, sha, write_profile
from replay_wide_av1_transport import replace


STRIPE = "codec-rtl/p1-stripe"
SOURCE = f"{STRIPE}/av1_camera_nv12_source.sv"
FRAME = f"{STRIPE}/av1_camera_buffered_frame.sv"
PACKET = f"{STRIPE}/av1_camera_buffered_packet.sv"
RESIDENT = f"{STRIPE}/av1_camera_stripe_packet.sv"
PINS = {
    SOURCE: "920740e60a0b8d05ec300575f787f656b812cf6d71aa97461704158ea3233968",
    FRAME: "2be8b03739ac0d1cf14ff574314c69d90aa1b6ed02ff25d6a593182cd4bc7f92",
    PACKET: "75e4d7e4f9681726a5734689aff3c5c24c457d2043791ad98b68b256b6edcebd",
    RESIDENT: "97a90936a36bb5a2004aeab74e961e0bb6f79f8b9f88afc7d26207e23a7bfc30",
}


def coordinate_source(text):
    text = replace(text, "    output logic [21:0] req_address,",
                   "    output logic [21:0] req_address,\n    output logic [18:0] req_coordinates,")
    text = replace(text, "    logic [21:0] byte_offset, saved_address;",
                   """    logic [21:0] byte_offset, saved_address;
    logic [18:0] offered_coordinates, saved_coordinates;
    logic [5:0] stripe_row;
    logic [1:0] stripe_word;""")
    text = replace(text, "    assign req_address = state == HOLD_REQUEST ? saved_address : byte_offset;",
                   """    assign req_address = state == HOLD_REQUEST ? saved_address : byte_offset;
    // Stripe, UV, local row, tile-local column, and 64-bit word.
    // The resident buffer extends the bottom stripe's last visible row.
    assign stripe_row = candidate_plane == 0 ? {block_y[0], cursor[0][7:3]} :
                                               {1'b0, block_y[0], cursor[candidate_plane][5:2]};
    assign stripe_word = candidate_plane == 0 ? cursor[0][2:1] : cursor[candidate_plane][1:0];
    assign offered_coordinates = {block_y[5:1], candidate_plane != 0, stripe_row, block_x, stripe_word};
    assign req_coordinates = state == HOLD_REQUEST ? saved_coordinates : offered_coordinates;""")
    return replace(text, "                    saved_address <= byte_offset;",
                   "                    saved_address <= byte_offset;\n                    saved_coordinates <= offered_coordinates;")


def resident_packet(text):
    text = replace(text, "    localparam logic [21:0] UV_OFFSET = 22'd2073600;\n"
                         "    localparam logic [21:0] END_OFFSET = 22'd3110400;\n", "")
    text = replace(text, "    logic [21:0] tile_req_offset[2], y_current, y_next, uv_current, uv_next;",
                   """    logic [18:0] tile_req_coordinates[2];
    logic [4:0] source_stripe[2], following_stripe;""")
    text = replace(text, """    assign y_current = 22'(stripe) * 22'd122880;
    assign uv_current = UV_OFFSET + 22'(stripe) * 22'd61440;
    assign y_next = stripe == 16 ? UV_OFFSET : y_current + 22'd122880;
    assign uv_next = stripe == 16 ? END_OFFSET : uv_current + 22'd61440;""",
                   "    assign following_stripe = stripe + 1'b1;")
    text = replace(text, """        logic [21:0] first_offset, end_offset;
        logic [11:0] line_index;
        logic [5:0] column;
        logic current_request;
        assign source_uv[t] = tile_req_offset[t] >= UV_OFFSET;
        assign first_offset = source_uv[t] ? uv_current : y_current;
        assign end_offset = source_uv[t] ? uv_next : y_next;
        assign line_index = 12'(tile_req_offset[t][21:5] - first_offset[21:5]);
        assign source_row[t] = 6'(line_index / 12'd60);
        assign column = 6'(line_index % 12'd60);
        assign source_column[t] = 5'(t == 0 ? column : column - 6'd30);
        assign source_word[t] = tile_req_offset[t][4:3];
        assign current_request = tile_req_offset[t] >= first_offset && tile_req_offset[t] < end_offset;""",
                   """        logic current_request;
        assign {source_stripe[t], source_uv[t], source_row[t], source_column[t], source_word[t]} =
            tile_req_coordinates[t];
        assign current_request = source_stripe[t] == stripe;""")
    text = replace(text, """        assign last_word_request[t] = tile_req_valid[t] && !current_request &&
                                      tile_req_offset[t] >= end_offset &&
                                      tile_req_offset[t] < end_offset + (source_uv[t] ? 22'd61440 : 22'd122880);""",
                   """        assign last_word_request[t] = tile_req_valid[t] && stripe < 16 &&
                                      source_stripe[t] == following_stripe;""")
    return replace(text, "        .mem_req_valid(tile_req_valid), .mem_req_ready(tile_req_ready), .mem_req_address(tile_req_offset),",
                   """        .mem_req_valid(tile_req_valid), .mem_req_ready(tile_req_ready), .mem_req_address(),
        .mem_req_coordinates(tile_req_coordinates),""")


def changed_sources(project):
    sources = {name: (project / name).read_bytes() for name in PINS}
    if {name: sha(data) for name, data in sources.items()} != PINS:
        raise ValueError("the b85 stripe request sources differ from the checked deck")
    text = {name: data.decode() for name, data in sources.items()}
    text[SOURCE] = coordinate_source(text[SOURCE])
    for name in (FRAME, PACKET):
        text[name] = replace(text[name], "    output logic [21:0] mem_req_address[2],",
                             "    output logic [21:0] mem_req_address[2],\n    output logic [18:0] mem_req_coordinates[2],")
    text[FRAME] = replace(text[FRAME], ".req_address(mem_req_address[t]),",
                          ".req_address(mem_req_address[t]),\n            .req_coordinates(mem_req_coordinates[t]),")
    text[PACKET] = replace(text[PACKET], ".mem_req_ready, .mem_req_address, .mem_rsp_valid,",
                           ".mem_req_ready, .mem_req_address, .mem_req_coordinates, .mem_rsp_valid,")
    text[RESIDENT] = resident_packet(text[RESIDENT])
    return {name: source.encode() for name, source in text.items()}


def stage(control, output):
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    identity = profile["source_identity"]
    if parent != BASE or profile["base_id"] != parent or sha(canonical(identity)) != parent:
        raise ValueError("expected the checked q118 transpose RAM and interval-writer profile")
    for name, pin in profile["preparation_sha256"].items():
        if sha((control / name / "preparation.json").read_bytes()) != pin:
            raise ValueError(f"the parent {name} preparation differs")
    rtl = changed_sources(control / "fit-project")
    host_root = control / "linux-module"
    host = {name: (host_root / name).read_bytes() for name in identity["linux_source_sha256"]}
    if {name: sha(data) for name, data in host.items()} != identity["linux_source_sha256"]:
        raise ValueError("the parent Linux source differs")
    firmware_spec = identity["firmware"]
    firmware = (host_root / firmware_spec["name"]).read_bytes()
    if sha(firmware) != firmware_spec["sha256"] or len(firmware) != firmware_spec["bytes"]:
        raise ValueError("the parent camera firmware differs")
    child = {**identity, "parent": parent, "scope": "P1 q118 with direct tile-to-stripe coordinates",
             "rtl_changes_sha256": {**identity["rtl_changes_sha256"], **{name: sha(data) for name, data in rtl.items()}}}
    return write_profile(control, output, preparation, verify, child, rtl, host, firmware)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("b85_q118_profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output directory must be new")
    print(stage(args.b85_q118_profile.resolve(), args.output.resolve())["base_id"])


if __name__ == "__main__":
    main()
