"""Generate the isolated I16 DC/AC map successor-precompute variant."""


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one sealed map-turnover anchor for {before!r}")
    return text.replace(before, after)


def shared_map(text):
    text = change(text, """    logic [1:0] coded_context_increment;

    assign in_ready = !rst && state == IDLE;
    assign bin_req_valid = !rst && state == REQUEST;
    assign bin_rsp_ready = !rst && state == RESPONSE;
    assign out_valid = !rst && state == OUTPUT;""", """    logic [1:0] coded_context_increment;
    typedef struct packed {
        logic valid;
        bin_kind_t kind;
        logic [3:0] pos;
        logic [8:0] ctx;
    } successor_t;
    successor_t branch_zero, branch_one, successor;
    bin_kind_t offered_kind;
    logic [3:0] offered_position, next_position;
    logic offer_successor, request_taken;

    assign in_ready = !rst && state == IDLE;
    assign bin_rsp_ready = !rst && state == RESPONSE;
    assign out_valid = !rst && state == OUTPUT;
    assign successor = bin_rsp_value ? branch_one : branch_zero;
    assign offer_successor = bin_rsp_ready && bin_rsp_valid && !bin_rsp_error && successor.valid;
    assign bin_req_valid = !rst && (state == REQUEST || offer_successor);
    assign request_taken = bin_req_valid && bin_req_ready;
    assign offered_kind = offer_successor ? successor.kind : bin_kind;
    assign offered_position = offer_successor ? successor.pos : position;
    assign next_position = offered_position + 4'd1;""")
    text = change(text, """    always_comb begin
        case (bin_kind)
            CODED:       bin_req_context = CODED_BASE + 9'(coded_context_increment);
            SIGNIFICANT: bin_req_context = SIGNIFICANT_BASE + 9'(position);
            LAST:        bin_req_context = LAST_BASE + 9'(position);
            default:     bin_req_context = 0;
        endcase
    end""", """    logic [8:0] registered_context;
    always_comb begin
        case (bin_kind)
            CODED:       registered_context = CODED_BASE + 9'(coded_context_increment);
            SIGNIFICANT: registered_context = SIGNIFICANT_BASE + 9'(position);
            LAST:        registered_context = LAST_BASE + 9'(position);
            default:     registered_context = 0;
        endcase
    end
    // The response selects a complete, registered candidate. Refill both
    // candidates only on admission, including a same-edge replacement.
    assign bin_req_context = offer_successor ? successor.ctx : registered_context;
    always_ff @(posedge clk) begin
        if (!rst && request_taken) begin
            branch_zero <= '{offered_kind != CODED && next_position < INFERRED_POSITION, SIGNIFICANT,
                             next_position, SIGNIFICANT_BASE + 9'(next_position)};
            branch_one <= '{offered_kind != LAST, offered_kind == CODED ? SIGNIFICANT : LAST, offered_position,
                            (offered_kind == CODED ? SIGNIFICANT_BASE : LAST_BASE) + 9'(offered_position)};
        end
    end""")
    text = change(text, "state <= bin_rsp_value ? REQUEST : OUTPUT;",
                  "state <= offer_successor ? (request_taken ? RESPONSE : REQUEST) : OUTPUT;")
    text = change(text, """                        bin_kind <= LAST;
                        state <= REQUEST;""", """                        bin_kind <= LAST;
                        state <= request_taken ? RESPONSE : REQUEST;""")
    return change(text, """                        position <= position + 1'b1;
                        bin_kind <= SIGNIFICANT;
                        state <= REQUEST;""", """                        position <= position + 1'b1;
                        bin_kind <= SIGNIFICANT;
                        state <= request_taken ? RESPONSE : REQUEST;""")


def scoreboard(text):
    begin = text.index("void run_bin(")
    end = text.index("unsigned test(", begin)
    text = text[:begin] + """uint64_t same_edge = 0, stalled_successor = 0;

bool run_bin(MapDecoder& dut, Bin expected, const Bin* successor, bool error, unsigned stalls, bool pending, bool admit) {
    if (!pending) {
        for (unsigned i = 0; i <= stalls; ++i) {
            check(dut.bin_req_valid && dut.bin_req_context == expected.first && !dut.in_ready &&
                  !dut.bin_rsp_ready && !dut.out_valid, "bin request context, order or hold differs");
            if (i < stalls) tick(dut);
        }
        dut.bin_req_ready = 1;
        tick(dut);
        dut.bin_req_ready = 0;
    }
    for (unsigned i = 0; i <= stalls; ++i) {
        check(dut.bin_rsp_ready && !dut.bin_req_valid && !dut.out_valid && !dut.in_ready, "issued bin was not outstanding");
        if (i < stalls) tick(dut);
    }
    dut.bin_rsp_value = expected.second;
    dut.bin_rsp_error = error;
    dut.bin_rsp_valid = 1;
    dut.bin_req_ready = admit;
    dut.eval();
    check(dut.bin_rsp_ready && bool(dut.bin_req_valid) == bool(successor),
          "lookahead issued or suppressed a wrong branch");
    if (successor) {
        check(dut.bin_req_context == successor->first, "registered successor chose the wrong context");
        if (admit) ++same_edge;
        else ++stalled_successor;
    }
    tick(dut);
    dut.bin_rsp_valid = 0;
    dut.bin_req_ready = 0;
    dut.eval();
    if (successor && !admit)
        check(dut.bin_req_valid && dut.bin_req_context == successor->first && !dut.bin_rsp_ready,
              "unaccepted lookahead changed at the register boundary");
    return successor && admit;
}

""" + text[end:]
    text = change(text, """    unsigned issued = 0;
    for (Bin bin : bins) {
        const bool error = static_cast<int>(issued) == error_at;
        run_bin(dut, bin, error, (tag + issued) % (stalls + 1));
        ++issued;
        if (error) break;
    }""", """    unsigned issued = 0;
    bool pending = false;
    for (Bin bin : bins) {
        const bool error = static_cast<int>(issued) == error_at;
        const Bin* successor = !error && issued + 1 < bins.size() ? &bins[issued + 1] : nullptr;
        const bool admit = stalls == 0 || (tag + issued) % (stalls + 1) != 0;
        pending = run_bin(dut, bin, successor, error, (tag + issued) % (stalls + 1), pending, admit);
        ++issued;
        if (error) break;
    }""")
    return change(text, """              << " compared_bins=" << bins << " stalls=" << stalls << '\\n';""",
                  """              << " compared_bins=" << bins << " stalls=" << stalls << " same_edge=" << same_edge
              << " stalled_successor=" << stalled_successor << '\\n';""")
