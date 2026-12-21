#include "Vavc_i_slice_macroblock_scheduler.h"

#include <array>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
constexpr unsigned width = 240, height = 135, area = width * height;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct Slice {
    unsigned tag, first, end, qp, transform8;
};

class Runner {
    Vavc_i_slice_macroblock_scheduler dut;
    unsigned context = 0;

    void tick() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void send_slice(const Slice& slice) {
        dut.eval();
        check(dut.slice_ready && !dut.slice_done_valid, "new slice was not admitted");
        dut.slice_valid = 1;
        dut.slice_tag = slice.tag;
        dut.first_mb = slice.first;
        dut.slice_qpy = slice.qp;
        dut.slice_transform_8x8_allowed = slice.transform8;
        tick();
        dut.slice_valid = 0;
    }

    void setup(const Slice& slice) {
        send_slice(slice);
        for (unsigned guard = 0; !dut.setup_valid && guard < height + 2; ++guard) tick();
        for (unsigned wait = 0; wait < 3; ++wait) {
            check(dut.setup_valid && !dut.slice_ready && !dut.mb_valid && !dut.cabac_cmd_valid &&
                  dut.setup_tag == slice.tag && dut.setup_first_mb == slice.first && dut.setup_qpy == slice.qp,
                  "slice initialization metadata changed or overlapped another transaction");
            tick();
        }
        dut.setup_ready = 1;
        tick();
        dut.setup_ready = 0;
        // The external test model initializes its context once, at slice setup.
        context = (slice.tag + slice.first + slice.qp) & 63;
        ++setups;
    }

    void begin_mb(const Slice& slice, unsigned address) {
        const unsigned x = address % width, y = address / width;
        const auto in_slice = [first = slice.first](int addr) { return addr >= int(first); };
        const bool left = x > 0 && in_slice(int(address) - 1);
        const bool top = y > 0 && in_slice(int(address) - int(width));
        const bool top_left = x > 0 && y > 0 && in_slice(int(address) - int(width) - 1);
        const bool top_right = x + 1 < width && y > 0 && in_slice(int(address) - int(width) + 1);
        const unsigned stalls = (address & 127) == 0 ? 2 : 0;
        for (unsigned wait = 0; wait <= stalls; ++wait) {
            check(dut.mb_valid && dut.mb_address == address && dut.mb_x == x && dut.mb_y == y &&
                  dut.mb_transform_8x8_allowed == slice.transform8 && dut.left_available == left &&
                  dut.top_available == top && dut.top_left_available == top_left && dut.top_right_available == top_right &&
                  !dut.setup_valid && !dut.slice_ready && !dut.cabac_cmd_valid,
                  "raster macroblock or same-slice neighbor availability differs");
            if (wait < stalls) tick();
        }
        ++issued;
        first_row_top_right_without_top += top_right && !top;
        dut.mb_ready = 1;
        tick();
        dut.mb_ready = 0;
    }

    void macroblock_command(unsigned address) {
        const unsigned mode = address % 3;
        dut.mb_cmd_valid = 1;
        dut.mb_cmd_mode = mode;
        dut.mb_cmd_state = context;
        dut.mb_cmd_mps = context & 1;
        dut.eval();
        check(dut.cabac_cmd_valid && !dut.mb_cmd_ready && dut.cabac_cmd_mode == mode &&
              dut.cabac_cmd_state == context && dut.cabac_cmd_mps == (context & 1), "MB command changed during backpressure");
        if ((address & 255) == 0) tick();
        dut.cabac_cmd_ready = 1;
        dut.eval();
        check(dut.mb_cmd_ready, "MB command did not transfer to the arithmetic engine");
        tick();
        dut.cabac_cmd_ready = dut.mb_cmd_valid = 0;
        ++macroblock_commands;
        internal_terminate_commands += mode == 2;
    }

    void macroblock_response(unsigned address, bool error = false, bool retire_too = true) {
        const unsigned mode = address % 3;
        const unsigned next_context = (context + address + 3) & 63;
        dut.cabac_rsp_valid = 1;
        dut.cabac_rsp_bin = address & 1;
        dut.cabac_rsp_context_valid = mode == 0;
        dut.cabac_rsp_state = next_context;
        dut.cabac_rsp_mps = next_context & 1;
        dut.cabac_rsp_error = error;
        dut.mb_retire_address = address;
        dut.mb_retire_valid = retire_too;
        dut.eval();
        check(dut.mb_rsp_valid && dut.mb_rsp_bin == (address & 1) && dut.mb_rsp_context_valid == (mode == 0) &&
              dut.mb_rsp_state == next_context && dut.mb_rsp_mps == (next_context & 1) && dut.mb_rsp_error == error &&
              !dut.mb_retire_ready && !dut.cabac_rsp_ready && !dut.cabac_cmd_valid,
              "response changed or macroblock retired ahead of its accepted CABAC reply");
        if ((address & 255) == 0) tick();
        dut.mb_rsp_ready = 1;
        dut.eval();
        check(dut.cabac_rsp_ready && dut.mb_retire_ready, "accepting the last response should permit macroblock retirement");
        tick();
        dut.mb_rsp_ready = dut.cabac_rsp_valid = dut.cabac_rsp_error = dut.mb_retire_valid = 0;
        if (mode == 0 && !error) context = next_context;
    }

    void terminate_command(unsigned address) {
        dut.eval();
        check(dut.cabac_cmd_valid && dut.cabac_cmd_mode == 2 && !dut.cabac_cmd_state && !dut.cabac_cmd_mps &&
              !dut.mb_cmd_ready && !dut.mb_rsp_valid && !dut.mb_retire_ready && !dut.mb_valid && !dut.cabac_rsp_ready,
              "end_of_slice must issue a single contextless terminate after macroblock retirement");
        if ((address & 127) == 0) tick();
        dut.cabac_cmd_ready = 1;
        tick();
        dut.cabac_cmd_ready = 0;
        check(dut.cabac_rsp_ready && !dut.cabac_cmd_valid && !dut.mb_valid && !dut.mb_rsp_valid,
              "end_of_slice must wait for its reply before advancing");
        ++termination_requests;
    }

    void terminate_response(bool last, bool context_valid = false, bool error = false) {
        dut.cabac_rsp_valid = 1;
        dut.cabac_rsp_bin = last;
        dut.cabac_rsp_context_valid = context_valid;
        dut.cabac_rsp_error = error;
        dut.eval();
        check(!dut.mb_rsp_valid, "slice terminate response leaked into the macroblock backend");
        tick();
        dut.cabac_rsp_valid = dut.cabac_rsp_context_valid = dut.cabac_rsp_error = 0;
        termination_ones += last;
    }

    void retire(unsigned address, bool error = false) {
        dut.mb_retire_address = address;
        dut.mb_retire_valid = 1;
        dut.mb_retire_error = error;
        dut.eval();
        check(dut.mb_retire_ready && !dut.cabac_cmd_valid, "macroblock-only retire did not transfer");
        tick();
        dut.mb_retire_valid = dut.mb_retire_error = 0;
    }

    void done(const Slice& slice, unsigned last, unsigned count, unsigned error = 0) {
        const unsigned done_stalls = 3;
        for (unsigned wait = 0; wait <= done_stalls; ++wait) {
            check(dut.slice_done_valid && dut.slice_done_tag == slice.tag && dut.slice_done_error == error &&
                  dut.slice_done_last_mb == last && dut.slice_done_count == count &&
                  !dut.slice_ready && !dut.mb_valid && !dut.setup_valid && !dut.cabac_cmd_valid && !dut.cabac_rsp_ready,
                  "slice completion, address, count, or ready/valid fence differs");
            if (wait != done_stalls) tick();
        }
        dut.slice_done_ready = 1;
        tick();
        dut.slice_done_ready = 0;
    }

public:
    unsigned setups = 0, issued = 0, macroblock_commands = 0, internal_terminate_commands = 0;
    unsigned termination_requests = 0, termination_ones = 0, first_row_top_right_without_top = 0;

    Runner() {
        dut.rst = 1;
        dut.slice_valid = dut.abort_slice = dut.setup_ready = dut.mb_ready = dut.mb_retire_valid = 0;
        dut.mb_retire_error = dut.mb_cmd_valid = dut.mb_rsp_ready = dut.cabac_cmd_ready = 0;
        dut.cabac_rsp_valid = dut.cabac_rsp_error = dut.cabac_rsp_context_valid = dut.slice_done_ready = 0;
        tick();
        dut.rst = 0;
    }

    void run(const Slice& slice) {
        check(slice.end > slice.first && slice.end <= area, "invalid expected slice endpoint");
        setup(slice);
        for (unsigned address = slice.first; address < slice.end; ++address) {
            begin_mb(slice, address);
            macroblock_command(address);
            macroblock_response(address);
            terminate_command(address);
            terminate_response(address + 1 == slice.end);
        }
        done(slice, slice.end - 1, slice.end - slice.first);
    }

    void check_faults() {
        const Slice invalid{60000, area, 0, 12, 1};
        send_slice(invalid);
        done(invalid, area, 0, 1);
        const Slice bad_qp{60001, 0, 0, 63, 1};
        send_slice(bad_qp);
        done(bad_qp, 0, 0, 1);

        const Slice fault{60002, area - 1, area, 22, 0};
        setup(fault);
        begin_mb(fault, fault.first);
        retire(fault.first - 1);
        done(fault, fault.first, 0, 2);

        setup(fault);
        begin_mb(fault, fault.first);
        macroblock_command(fault.first);
        macroblock_response(fault.first, true, false);
        retire(fault.first);
        done(fault, fault.first, 0, 2);

        setup(fault);
        begin_mb(fault, fault.first);
        retire(fault.first);
        terminate_command(fault.first);
        terminate_response(true, true);
        done(fault, fault.first, 1, 3);

        setup(fault);
        begin_mb(fault, fault.first);
        retire(fault.first);
        terminate_command(fault.first);
        terminate_response(false, false, true);
        done(fault, fault.first, 1, 3);

        setup(fault);
        begin_mb(fault, fault.first);
        retire(fault.first);
        terminate_command(fault.first);
        terminate_response(false);
        done(fault, fault.first, 1, 4);

        setup(fault);
        begin_mb(fault, fault.first);
        macroblock_command(fault.first);
        dut.abort_slice = 1;
        tick();
        dut.abort_slice = 0;
        done(fault, fault.first, 0, 5);
    }
};
}

int main(int argc, char** argv) try {
    check(argc == 2, "expected Sony slice range vectors");
    std::ifstream input(argv[1]);
    check(bool(input), "could not open source slice vectors");
    Runner runner;
    Slice slice;
    unsigned slices = 0;
    while (input >> slice.tag >> slice.first >> slice.end >> slice.qp >> slice.transform8) {
        runner.run(slice);
        ++slices;
    }
    check(input.eof() && slices == 232, "incomplete original I-slice coverage");
    check(runner.setups == slices && runner.issued == 939600 && runner.termination_requests == runner.issued &&
          runner.termination_ones == slices, "original slice or macroblock count differs");
    std::cout << slices << ' ' << runner.issued << ' ' << runner.macroblock_commands << ' '
              << runner.termination_requests << ' ' << runner.termination_ones << ' '
              << runner.internal_terminate_commands << '\n';
    runner.check_faults();
    const Slice midrow{60003, 21, 611, 19, 1};
    runner.run(midrow);
    check(runner.first_row_top_right_without_top == 1, "top-right neighbor transition was not exercised");
    std::cout << 8 << ' ' << midrow.end - midrow.first << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
