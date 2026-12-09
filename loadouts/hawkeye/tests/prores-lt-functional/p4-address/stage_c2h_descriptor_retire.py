#!/usr/bin/env python3
"""Register retirement before it clears the private C2H descriptor words."""

import json

from stage_c2h_ar import HERE, digest, replace
from stage_c2h_descriptor_capture import TOP


BASE = "4dd19d0100b8fe6b3bcf72e70483c765ce8a2088098ad886d521b4868cd68cf2"
CONTROL = "bd1af192f6cbd32d398e2d6dfe840595f550858a844f4a562904173343cb6bfe"
BENCH_SHA = "af978305ee4c0c27e58d1934f77793c4ae97cfc07d1ffb4a468bc22d46b8f332"
DIRECTED = HERE / "c8-c2h-descriptor-retire-directed.json"


def descriptor_retire(original):
    if digest(original) != CONTROL:
        raise ValueError("expected the exact fitted 4dd C2H reservation source")
    source = replace(original.decode(), "    wire host_ack = bar_write && bar_address == ACK && bar_writedata == 1;",
                     """    wire host_ack = bar_write && bar_address == ACK && bar_writedata == 1;
    (* preserve, dont_retime *) logic clear_descriptor;
    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) clear_descriptor <= 0;
        else clear_descriptor <= (state == NOT_ACQUIRED && host_ack) || (state == RELEASE && release_ready);
    end""")
    clear = "                    cmd_host_base <= 0;\n                    cmd_host_span <= 0;\n"
    if source.count(clear) != 2:
        raise ValueError("expected the two exact release and not-acquired clears")
    source = source.replace(clear, "")
    return replace(source, "            // An IDLE write can retire alongside GO.", """            // Retiring a descriptor enters IDLE immediately. Its private
            // address/span clear finishes before any new lease can submit.
            if (clear_descriptor) begin
                cmd_host_base <= 0;
                cmd_host_span <= 0;
            end
            // An IDLE write can retire alongside GO.""").encode()


def checked_sources(original):
    changed = descriptor_retire(original)
    proof = json.loads(DIRECTED.read_text())
    if (proof["base_id"] != BASE or proof["physical_hardware"] or
            proof["control_sha256"] != CONTROL or proof["candidate_sha256"] != digest(changed) or
            proof["testbench_sha256"] != BENCH_SHA or
            proof["bar_acceptance_latency_delta_cycles"] != 0 or proof["compared_cycles"] < 400 or
            proof["stale_descriptor_checks"] != 2 or proof["first_idle_write_checks"] != 2 or
            proof["rejected_ack_checks"] != 2 or proof["private_clear_returns"] != 2 or
            proof["reads"] != 5 or proof["posted_tlps"] != 6):
        raise ValueError("the C2H clear event does not match its directed proof")
    return {TOP: changed}
