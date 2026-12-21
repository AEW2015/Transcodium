"""Produce a V11 overlay from the V9d source snapshot. No device access."""
import argparse
from pathlib import Path
import hashlib
import re

BASE = "11cb87affd4e920afb2513112984758d988dee4bda6c92fb5c1fd823b7051b71"

# V11 seed 7 had +173 ps and +157 ps fast hold on this shared PHY lane.
# Quartus-generated names are revision-specific. Verify exact routed sites
# and the matching PHY source at all corners before using a new image.
READ_RETURN = {
    "ddr|a_bridge|read_path|word_data_rtl_0_bypass[11]": "FF_X67_Y93_N28",
    "ddr|a_bridge|read_path|word_data~257": "FF_X67_Y93_N47",
}


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected parent integration at {old!r}")
    return text.replace(old, new)


def local_pair(source):
    # Remove the late grant from the enable of the two wide pair payloads.
    # The existing command link has the same two-entry handshake and latency.
    source = replace(source, "scratch67_link #(.WIDTH($bits(offer_t))) pair_cut",
                     "scratch111_command #(.WIDTH($bits(offer_t))) pair_cut")
    # The wrap bit differs exactly at full occupancy. Compare pointers
    # directly instead of placing subtractors in the backpressure path.
    source = replace(source, "(wput-wget)==(W+1)'(1<<W)", "wput=={~wget[W],wget[W-1:0]}")
    source = replace(source, "(rput-rget)==(R+1)'(1<<R)", "rput=={~rget[R],rget[R-1:0]}")
    return source


def host_credit(parent, board):
    """Use only registered occupancy for new credits in the Bank A host mux."""
    path = "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"
    rtl = (parent/path).read_text()
    if hashlib.sha256(rtl.encode()).hexdigest() != "45f573c1d2cd6861a1a49602c55d059bbcd2952f9c5b9b7a1a8e1b279fd6e774":
        raise ValueError("Unexpected arbiter source")
    rtl = replace(rtl, "    parameter bit CACHE_DIRECT_READ_ID = 1'b0",
                  "    parameter bit CACHE_DIRECT_READ_ID = 1'b0,\n    parameter bit REGISTERED_WRITE_ROOM = 1'b0")
    rtl = replace(rtl, " || reclaim_write;", """ ||
                                    (!REGISTERED_WRITE_ROOM && reclaim_write);""")
    rtl = replace(rtl, "        // Reclaim can affect room only at full occupancy.",
                  """        // Host mux grants see a freed slot on the following clock.
        // Locked grants, acceptance, ID checks and retirement are unchanged.
        // Reclaim can affect room only at full occupancy.""")
    board = replace(board, ".REGISTER_BASE_READ_OUTPUT(1'b1)) host_mux",
                    ".REGISTER_BASE_READ_OUTPUT(1'b1), .REGISTERED_WRITE_ROOM(1'b1)) host_mux")
    return board, path, rtl


def stage(parent, dest, seed, pair=False, pin_return=False, registered_room=False):
    if (parent / "boot-candidate-base-id.txt").read_text().strip() != BASE:
        raise ValueError("V9d parent required")
    if not 1 <= seed < 10000:
        raise ValueError("Invalid seed")
    files = {name: (parent / name).read_text() for name in (
        "m6_bar_window.sv", "m6_native.sv", "p4_v2_board_fit.svh", "hawkeye_prores_av1_fit.qsf")}
    bar, native, board, qsf = files.values()
    bar = replace(bar, "fault, close_complete,", "fault, close_complete, park_ready,")
    a, b = bar.index("    // Require the explicit CLOSE"), bar.index("    assign selected = enable")
    bar = bar[:a] + bar[b:]
    bar = replace(bar, "    wire usable =", """    // The park request uses a separate CSR. No partial descriptor,
    // response, fence, codec task or memory owner can survive the handoff.
    wire empty_window = phase==EDIT && !write && !active_fence &&
        !busy && !fault && enable && reset_n && interlock_ok && !(|occupied) &&
        codec_idle && upload_idle && copy_idle && copy_drained && memory_idle;
    assign park_ready = empty_window && !closed && written==0;
    assign close_complete = empty_window && closed;
    wire usable =""")
    native = replace(native, "input logic h2c_mailbox_up, close_complete,", """input logic h2c_mailbox_up, close_complete, park_ready,
    input logic park_request, resume_request,
    output logic parked, saw_master_off,""")
    native = replace(native, "    logic session_closed;", """    logic session_closed;
    // Park is reversible. Terminal CLOSE, fault and reset are not.
    wire stopped = session_closed || parked;
    logic park_poll, wake_poll;
    wire status_poll;""")
    native = native.replace("&& !session_closed;", "&& !stopped;")
    native = native.replace("(bus_master || session_closed)", "(bus_master || stopped)")
    native = replace(native, "            session_closed <= 0;", """            session_closed <= 0;
            parked <= 0;
            park_poll <= 0;
            wake_poll <= 0;
            saw_master_off <= 0;""")
    native = replace(native, "            if (session_armed && admitted && requester_confirmed && close_complete &&", """            if (parked && !bus_master) saw_master_off <= 1;
            // A zero-gap x1 read can arrive on the command edge. Retain
            // only a fully qualified command for exactly the next cycle.
            // Recheck all gates and the aligned read payload before use.
            park_poll <= 0;
            wake_poll <= 0;
            // The hardware sequence and requester are never reset by park.
            // A wake needs an explicit command following an observed BME cycle.
            if (session_armed && admitted && requester_confirmed && requester_stable &&
                !native_fault && !session_closed && park_ready && h2c_drained &&
                copy_drained && !h2c_valid && !copy_valid) begin
                if (rx_valid) begin
                    park_poll <= park_request && !parked;
                    wake_poll <= resume_request && parked && saw_master_off;
                end else if ((park_request || (park_poll && status_poll)) && !parked) begin
                    parked <= 1;
                    saw_master_off <= 0;
                end else if ((resume_request || (wake_poll && status_poll)) && parked && saw_master_off) begin
                    parked <= 0;
                    saw_master_off <= 0;
                end
            end
            if (session_armed && admitted && requester_confirmed && close_complete &&""")
    native = replace(native, "    logic [255:0] rx_sample_tlp;", """    logic [255:0] rx_sample_tlp;
    // Only a single-dword, full-enable memory read of BAR0 status.
    assign status_poll = rx_sample_valid && rx_sample_enabled && rx_sample_sop &&
                         rx_sample_eop && !rx_sample_error && rx_sample_tlp[31:24]==0 &&
                         rx_sample_tlp[15:14]==0 && rx_sample_tlp[9:0]==1 &&
                         rx_sample_tlp[39:32]==8'h0f && rx_sample_tlp[75:64]==12'h9f8;""")
    native = replace(native, "(!bus_master && !session_closed)", "(!bus_master && !stopped)")
    native = replace(native, "(session_closed && (h2c_valid || copy_valid))",
                     "(stopped && (h2c_valid || copy_valid))")
    board = replace(board, "    wire [31:0] arm_read;", """    wire [31:0] arm_read;
    wire parked, saw_master_off, park_ready;
    wire state_csr = offset==12'h8f8;
    wire park_request = state_csr && write_valid && write_data==32'h5041524b;
    wire resume_request = state_csr && write_valid && write_data==32'h57414b45;
    wire [31:0] owner_state = state_csr ?
        {25'd0,saw_master_off,core_bus_master,parked,4'd0} : 0;""")
    board = replace(board, "v2_payload_read=arm_read |", "v2_payload_read=owner_state | arm_read |")
    board = replace(board, ".write_valid(write_valid && core_admit),",
                    ".write_valid(write_valid && core_admit && core_bus_master && !state_csr && !parked),")
    qsf = replace(qsf, "-name SEED 7\n", f"-name SEED {seed}\n")
    if pin_return:
        if not pair or (seed != 7 and not registered_room):
            raise ValueError("Read return experiment requires the revised DDR seed 7")
        for node, site in READ_RETURN.items():
            if node in qsf or site in qsf:
                raise ValueError("Conflicting read return assignment")
            qsf += f"\nset_location_assignment {site} -to {{{node}}}\n"
    outputs = dict(zip(files, (bar,native,board,qsf)))
    sha = hashlib.sha256(b"hawkeye-park-v2\0"+bytes.fromhex(BASE))
    if pair:
        outputs["scratch38.sv"] = local_pair((parent/"scratch38.sv").read_text())
    if registered_room:
        board, path, rtl = host_credit(parent, board)
        outputs["p4_v2_board_fit.svh"] = board
        outputs[path] = rtl
    for contents in outputs.values():
        sha.update(hashlib.sha256(contents.encode()).digest())
    base = sha.hexdigest()
    top = "hawkeye_prores_av1_fit.sv"
    outputs[top] = replace((parent/top).read_text(), "BASE_ID = 256'h"+BASE, "BASE_ID = 256'h"+base)
    outputs["boot-candidate-base-id.txt"] = base+"\n"
    dest.mkdir(mode=0o700)
    for name, contents in outputs.items():
        (dest/name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        (dest/name).write_text(contents)
    print(base)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("parent", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--local-pair",action="store_true",help="Use the local two-entry buffer for DDR A pair admission")
    p.add_argument("--pin-read-return", action="store_true", help="Try the two measured Bank A capture sites")
    p.add_argument("--registered-room", action="store_true", help="Delay same-cycle credit reuse in the host mux")
    args = p.parse_args()
    stage(args.parent, args.dest, args.seed, args.local_pair, args.pin_read_return, args.registered_room)
