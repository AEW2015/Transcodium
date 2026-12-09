#!/usr/bin/env python3
"""Give C2H reservation admission a dedicated registered state bit."""

import json

from stage_c2h_ar import HERE, digest, replace
from stage_c2h_descriptor_capture import TOP


BASE = "419269854ff16131ccca266f8cd9e8dfedff9dbb966fabc3f65a747c78057676"
CONTROL = "8d75887947e45d1c8ad0ca421eab25873059f527a216a62501aa9723f69ec6d8"
TESTBENCH = "cc287a053fef05db441e782b079ac0819f65ed5578b7546b83bb0ccc086029b0"
DIRECTED = HERE / "c8-c2h-reserve-boundary-directed.json"


def reserve_boundary(original):
    if digest(original) != CONTROL:
        raise ValueError("expected the exact 4192 gated C2H descriptor source")
    source = replace(original.decode(), "{IDLE, RESERVE, SUBMIT, ACTIVE, WAIT_ACK, RELEASE, NOT_ACQUIRED, LOCKED}",
                     "{IDLE, SUBMIT, ACTIVE, WAIT_ACK, RELEASE, NOT_ACQUIRED, LOCKED}")
    source = replace(source, "    logic [CLOCK_BITS-1:0] reserve_ticks;", """    logic [CLOCK_BITS-1:0] reserve_ticks;
    (* preserve, dont_retime *) logic reserve_pending;""")
    source = replace(source, "    logic [31:0] descriptor_data;", """    logic [31:0] descriptor_data;
    wire accepts_bar = state == IDLE && !reserve_pending;
    wire starts_reservation = accepts_bar && bar_write && bar_address == GO &&
                              bar_writedata == 1 && target[31:1] == 0;
    wire reserve_expired = reserve_ticks == CLOCK_BITS'(RESERVE_TIMEOUT);

    // Keep reservation admission independent of the ACK and release phase decode.
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) reserve_pending <= 0;
        else reserve_pending <= starts_reservation || (reserve_pending && !reserve_ready && !reserve_expired);
    end""")
    source = replace(source, "descriptor_write <= state == IDLE && bar_write ?",
                     "descriptor_write <= accepts_bar && bar_write ?")
    source = replace(source, "    assign dma_busy = state != IDLE && state != NOT_ACQUIRED;\n"
                             "    assign reserve_valid = state == RESERVE;",
                     "    assign dma_busy = reserve_pending || (state != IDLE && state != NOT_ACQUIRED);\n"
                     "    assign reserve_valid = reserve_pending;")
    source = replace(source, "            case (state)\n                IDLE: if (bar_write) begin",
                     "            case (state)\n                IDLE: if (accepts_bar && bar_write) begin")
    source = replace(source, "                            state <= target[31:1] == 0 ? RESERVE : NOT_ACQUIRED;",
                     "                            if (target[31:1] != 0) state <= NOT_ACQUIRED;")
    source = replace(source, """                RESERVE: if (reserve_ready) begin
                    length <= reserve_length;
                    slot <= reserve_slot;
                    state <= SUBMIT;
                end else if (reserve_ticks == CLOCK_BITS'(RESERVE_TIMEOUT)) begin
                    final_status <= 7;
                    state <= NOT_ACQUIRED;
                end else reserve_ticks <= reserve_ticks + 1'b1;
""", "")
    return replace(source, "            endcase\n        end\n    end\n\n    hawkeye_dma_c2h", """            endcase
            if (reserve_pending) begin
                if (reserve_ready) begin
                    length <= reserve_length;
                    slot <= reserve_slot;
                    state <= SUBMIT;
                end else if (reserve_expired) begin
                    final_status <= 7;
                    state <= NOT_ACQUIRED;
                end else reserve_ticks <= reserve_ticks + 1'b1;
            end
        end
    end

    hawkeye_dma_c2h""").encode()


def checked_sources(original):
    changed = reserve_boundary(original)
    proof = json.loads(DIRECTED.read_text())
    if (proof["base_id"] != BASE or proof["physical_hardware"] or
            proof["control_sha256"] != CONTROL or proof["candidate_sha256"] != digest(changed) or
            proof["testbench_sha256"] != TESTBENCH or
            proof["reservation_acceptance_latency_delta_cycles"] != 0 or
            proof["compared_cycles"] < 200 or proof["reservation_stalled_cycles"] < 32 or
            proof["asynchronous_cancels"] != 2 or proof["quarantine_cases"] != 1 or
            proof["reads"] != 4 or proof["posted_tlps"] != 4):
        raise ValueError("the dedicated reservation state does not match its directed proof")
    return {TOP: changed}
