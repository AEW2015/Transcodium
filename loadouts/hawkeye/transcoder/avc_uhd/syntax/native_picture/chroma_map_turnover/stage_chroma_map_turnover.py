#!/usr/bin/env python3
"""Stage chroma single-bin map turnover against the exact native VCL4 owner."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
WORKER = "avc_cabac_chroma420_residual.sv"
WORKER_SHA = "63eca2959801453bcc2a3bee414da6707a18cea9b0f0f12e8b64ce45fdcf145d"


def replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one pinned chroma map anchor for {old!r}")
    return source.replace(old, new)


def overlay(body):
    if sha256(body).hexdigest() != WORKER_SHA:
        raise ValueError("unrecognized original chroma level worker")
    source = body.decode()
    source = replace(source, "    logic [8:0] map_context, level_context;", """    logic [8:0] held_map_context, level_context, prepared_last, prepared_next_sig, successor_context;
    logic [8:0] sig_base, last_base;
    logic prepared_next_valid, offered_map, accepted_map, offers_last;
    logic [3:0] offered_position, next_position;""")
    source = replace(source, """        case (map_kind)
            CBF: map_context = (is_dc ? 9'd97 : 9'd101) + 9'(cbf_increment);
            SIGNIFICANT: map_context = (is_dc ? 9'd149 : 9'd152) + 9'(position);
            LAST: map_context = (is_dc ? 9'd210 : 9'd213) + 9'(position);
            default: map_context = 0;
        endcase
""", "")
    source = replace(source, """    assign bin_req_valid = !rst && (state == MAP_REQUEST || (state == LEVEL_WAIT && level_req));
    assign bin_req_mode = state == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_req_context = state != LEVEL_WAIT ? map_context :
                             level_mode == 0 ? level_context + (is_dc ? 9'd30 : 9'd39) : 9'd0;
    assign bin_rsp_ready = !rst && (state == MAP_RESPONSE || (state == LEVEL_WAIT && level_rsp_ready));""", """    assign sig_base = is_dc ? 9'd149 : 9'd152;
    assign last_base = is_dc ? 9'd210 : 9'd213;
    assign offers_last = map_kind == SIGNIFICANT && bin_rsp_value;
    assign offered_map = !rst && state == MAP_RESPONSE && bin_rsp_valid && !bin_rsp_error &&
                         (map_kind == CBF ? bin_rsp_value : bin_rsp_value ? offers_last : prepared_next_valid);
    assign successor_context = offers_last ? prepared_last : prepared_next_sig;
    assign bin_req_valid = !rst && (state == MAP_REQUEST || offered_map || (state == LEVEL_WAIT && level_req));
    assign bin_req_mode = state == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_req_context = offered_map ? successor_context : state != LEVEL_WAIT ? held_map_context :
                             level_mode == 0 ? level_context + (is_dc ? 9'd30 : 9'd39) : 9'd0;
    assign bin_rsp_ready = !rst && (state == MAP_RESPONSE || (state == LEVEL_WAIT && level_rsp_ready));
    assign accepted_map = bin_req_valid && bin_req_ready && (state == MAP_REQUEST || offered_map);
    assign offered_position = offered_map && map_kind != CBF && !bin_rsp_value ? position + 4'd1 : position;
    assign next_position = state == MAP_REQUEST && map_kind == CBF ? 4'd0 : offered_position + 4'd1;

    // The response mux selects already registered context addresses. An
    // accepted successor also prepares the candidates for its own response.
    always_ff @(posedge clk) if (accepted_map) begin
        prepared_last <= last_base + 9'(offered_position);
        prepared_next_sig <= sig_base + 9'(next_position);
        prepared_next_valid <= offered_position < terminal - 4'd1;
    end""")
    source = replace(source, """                    map_kind <= CBF;
                    state <= pattern != 3 && use_block ? MAP_REQUEST : EMIT;""", """                    map_kind <= CBF;
                    held_map_context <= (is_dc ? 9'd97 : 9'd101) + 9'(cbf_increment);
                    state <= pattern != 3 && use_block ? MAP_REQUEST : EMIT;""")
    source = replace(source, """                MAP_RESPONSE: if (bin_rsp_valid) begin
                    if (bin_rsp_error) begin""", """                MAP_RESPONSE: if (bin_rsp_valid && bin_rsp_ready) begin
                    if (offered_map && !accepted_map) held_map_context <= successor_context;
                    if (bin_rsp_error) begin""")
    source = replace(source, "                        state <= bin_rsp_value ? MAP_REQUEST : EMIT;",
                     "                        state <= !bin_rsp_value ? EMIT : accepted_map ? MAP_RESPONSE : MAP_REQUEST;")
    source = replace(source, """                        map_kind <= LAST;
                        state <= MAP_REQUEST;""", """                        map_kind <= LAST;
                        state <= accepted_map ? MAP_RESPONSE : MAP_REQUEST;""")
    return replace(source, """                        position <= position + 4'd1;
                        map_kind <= SIGNIFICANT;
                        state <= MAP_REQUEST;""", """                        position <= position + 4'd1;
                        map_kind <= SIGNIFICANT;
                        state <= accepted_map ? MAP_RESPONSE : MAP_REQUEST;""").encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = overlay(args.source.read_bytes())
    with args.output.open("xb") as destination:
        destination.write(result)
    print(sha256(result).hexdigest(), args.output)


if __name__ == "__main__":
    main()
