"""Fail the native row result even when reconstruction errors after CABAC drains."""

from hashlib import sha256

from stage_header_lookahead import TOP, change


ENABLED_ROW_SHA = "0e4548a43e62f36323acd234cbb621366c1ca5f319fc8324a4d74d6fdadf2428"


def guarded_row(original, enabled):
    if enabled and sha256(original).hexdigest() != ENABLED_ROW_SHA:
        raise ValueError("late-fault guard requires the exact measured native lookahead row top")
    text = original.decode()
    text = change(text, "logic next_header_ready, next_header_valid, abort_lookahead;",
                  "logic next_header_ready, next_header_valid, abort_lookahead;\n"
                  "    logic latched_lookahead_fault, entropy_end_of_slice, reset_retired_owners;")
    text = change(text, "assign abort_lookahead = slice_fault || failed;",
                  "assign abort_lookahead = slice_fault || failed;\n"
                  "        assign latched_lookahead_fault = slice_fault;")
    text = change(text, "assign abort_lookahead = 0;",
                  "assign abort_lookahead = 0;\n        assign latched_lookahead_fault = 0;")
    text = change(text, "    assign done_error = entropy_error;", """    // Entropy can be in DRAIN or DONE by the time an older owner fails.
    // Report the live or sticky fault, and reset local owners with the sticky
    // form so resetting reconstruction cannot remove its own fault input.
    assign done_error = entropy_error || abort_lookahead;
    assign end_of_slice = entropy_end_of_slice && !abort_lookahead;
    assign reset_retired_owners = rst || (entropy_done && (entropy_error || latched_lookahead_fault));""")
    text = change(text, "        .done_ready(done_ready && recon_idle && chroma_empty), .end_of_slice, .done_error(entropy_error),",
                  "        .done_ready(done_ready && recon_idle && chroma_empty),\n"
                  "        .end_of_slice(entropy_end_of_slice), .done_error(entropy_error),")
    text = change(text, "        .clk, .reset(rst || (entropy_done && entropy_error)),\n",
                  "        .clk, .reset(reset_retired_owners),\n")
    text = change(text, "        .clk, .reset(rst || (entropy_done && entropy_error)), .slice_start(event_valid && event_ready),",
                  "        .clk, .reset(reset_retired_owners), .slice_start(event_valid && event_ready),")
    return text.encode()


def apply_guard(files, enabled):
    return {**files, TOP: guarded_row(files[TOP], enabled)}
