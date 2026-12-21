#!/usr/bin/env python3
"""Replace the verified adapter's single-request issue logic in private scratch."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil


HERE = Path(__file__).resolve().parent
BASELINE = HERE.parent / "bank_a"
ADAPTER = "av1_camera_axi_lines.sv"
ISSUE = "av1_camera_line_issue.sv"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def replace(text, before, after):
    if text.count(before) != 1:
        raise ValueError("verified adapter edit anchor changed")
    return text.replace(before, after)


def uv_strip(text):
    text = replace(text, "    logic [1:0] pending_chroma;\n    logic [1:0] cache_valid[2];\n"
                   "    logic [27:0] cache_tag[2][2];\n    logic [255:0] cache_line[2][2];",
                   "    logic [4:0] pending_index[2];\n    logic [16:0] cache_valid[2];\n"
                   "    logic [27:0] cache_tag[2][17];\n    logic [255:0] cache_line[2][17];")
    text = replace(text, "        logic [21:0] plane_offset;", """        logic [21:0] plane_offset;
        logic [27:0] request_line, tag_read;
        logic [4:0] request_index;
        logic [255:0] data_read;
        logic valid_read, request_fire, cache_write;
        // The 1,920-byte pitch is 60 native lines. Dividing the line number
        // by four gives a stride of 15, unique across the 16 UV rows in a leaf.
        assign request_line = (chroma ? uv_base : y_base) + 28'(plane_offset[21:5]);
        assign request_index = chroma ? {1'b0, request_line[5:2]} + 5'd1 : 5'd0;
        assign request_fire = req_valid[port] && req_ready[port];
        assign cache_write = port_state[port] == MISS && return_complete && response_port == 1'(port) && !return_error;

        always_ff @(posedge clk) begin
            if (request_fire) begin
                tag_read <= cache_tag[port][request_index];
                data_read <= cache_line[port][request_index];
                valid_read <= cache_valid[port][request_index];
            end
            if (cache_write) begin
                cache_tag[port][pending_index[port]] <= pending_line[port];
                cache_line[port][pending_index[port]] <= rdata;
            end
        end""")
    text = replace(text, "cache_valid[port][pending_chroma[port]] &&\n"
                   "                           cache_tag[port][pending_chroma[port]] == pending_line[port]",
                   "valid_read && tag_read == pending_line[port]")
    text = replace(text, "FREE: if (req_valid[port] && req_ready[port]) begin\n"
                   "                    pending_line[port] <= (chroma ? uv_base : y_base) + 28'(plane_offset[21:5]);",
                   "FREE: if (request_fire) begin\n                    pending_line[port] <= request_line;")
    text = replace(text, "pending_chroma[port] <= chroma;", "pending_index[port] <= request_index;")
    text = replace(text, "cache_line[port][pending_chroma[port]][pending_word[port]*64 +: 64]",
                   "data_read[pending_word[port]*64 +: 64]")
    text = replace(text, "                    if (!return_error) begin\n"
                   "                        cache_valid[port][pending_chroma[port]] <= 1;\n"
                   "                        cache_tag[port][pending_chroma[port]] <= pending_line[port];\n"
                   "                        cache_line[port][pending_chroma[port]] <= rdata;\n"
                   "                    end", "                    if (cache_write) cache_valid[port][pending_index[port]] <= 1;")
    return text


def stage(output, use_uv_strip=False):
    source = BASELINE / ADAPTER
    pinned = json.loads((BASELINE / "camera-bank-a-line-result.json").read_text())["source_sha256"][ADAPTER]
    if digest(source) != pinned:
        raise ValueError("the source differs from the verified Bank A line adapter")
    text = source.read_text()
    text = replace(text, "    typedef enum logic [1:0] {SELECT, OFFER, RETURN, DRAIN} axi_state_t;\n", "")
    text = replace(text, "    axi_state_t axi_state;\n    logic active, owner, prefer_second, bad_surface;",
                   "    logic active, bad_surface;")
    text = replace(text, "    logic selected;\n    logic invalid_surface;\n"
                   "    logic select_owner, return_beat, return_error, return_complete;",
                   "    logic invalid_surface, line_idle, response_port, return_error, return_complete;")
    text = replace(text, "axi_state == SELECT &&\n", "line_idle &&\n")
    begin = text.index("    assign selected = ")
    stop = text.index("\n    always_ff", begin)
    text = text[:begin] + """    av1_camera_line_issue #(.READ_ID(READ_ID)) issue (
        .clk, .rst, .miss_valid(miss_ready), .miss_line(pending_line),
        .idle(line_idle), .response_valid(return_complete), .response_port, .response_error(return_error),
        .arvalid, .arready, .araddr, .arlen, .arid, .rvalid, .rready, .rid, .rresp, .rlast
    );
""" + text[stop:]
    text = replace(text, "            axi_state <= SELECT;\n            owner <= 0;\n            prefer_second <= 0;\n", "")
    text = replace(text, "(return_beat && (!rlast || return_error))", "(return_complete && return_error)")
    begin = text.index("\n            case (axi_state)")
    stop = text.index("\n        end\n    end", begin)
    text = text[:begin] + text[stop:]
    text = replace(text, "return_complete && owner == 1'(port)", "return_complete && response_port == 1'(port)")
    if use_uv_strip:
        text = uv_strip(text)
    output.mkdir()
    (output / ADAPTER).write_text(text)
    shutil.copyfile(HERE / ISSUE, output / ISSUE)
    record = {"original_adapter_sha256": pinned, "uv_strip_cache": use_uv_strip,
              "source_sha256": {filename: digest(output / filename) for filename in (ADAPTER, ISSUE)}}
    (output / "preparation.json").write_text(json.dumps(record, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--uv-strip", action="store_true")
    args = parser.parse_args()
    stage(args.output, args.uv_strip)


if __name__ == "__main__":
    main()
