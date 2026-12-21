#include "Vavc_cabac_mb_skip.h"
#include <iostream>
#include <stdexcept>

namespace {
void require(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(message);
}

class Test {
    Vavc_cabac_mb_skip dut;
    unsigned address = 123;

    void cycle() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }

    void require_result(bool skip, bool error, unsigned state, bool mps) const {
        require(dut.result_valid && !dut.mb_ready && !dut.lookup_valid && !dut.cmd_valid && !dut.rsp_ready,
                "invalid result phase");
        require(dut.result_address == address && dut.result_skipped == skip && dut.result_error == error,
                "wrong macroblock result");
        require(dut.result_context_valid == !error && dut.result_state == state && dut.result_mps == mps,
                "wrong context update in result");
    }

    void consume_result() {
        dut.result_ready = 1;
        cycle();
        dut.result_ready = 0;
        require(dut.mb_ready && !dut.result_valid, "result did not retire once");
        ++address;
    }

public:
    void reset() {
        dut.rst = 1;
        dut.mb_valid = 0;
        dut.lookup_ready = 0;
        dut.context_valid = 0;
        dut.cmd_ready = 0;
        dut.rsp_valid = 0;
        dut.result_ready = 0;
        cycle();
        require(!dut.mb_ready && !dut.lookup_valid && !dut.context_ready && !dut.cmd_valid &&
                !dut.rsp_ready && !dut.result_valid, "active handshake during reset");
        dut.rst = 0;
        dut.eval();
        require(dut.mb_ready, "reset did not return to idle");
    }

    void request(unsigned type, unsigned flags) {
        require(dut.mb_ready, "input busy at new macroblock");
        dut.mb_address = address;
        dut.mb_slice_type = type;
        dut.left_available = flags & 1;
        dut.left_skipped = (flags >> 1) & 1;
        dut.top_available = (flags >> 2) & 1;
        dut.top_skipped = (flags >> 3) & 1;
        dut.mb_valid = 1;
        cycle();
        dut.mb_valid = 0;
        dut.mb_address = 65535;
        dut.mb_slice_type = 15;
        dut.left_available = !dut.left_available;
        dut.top_available = !dut.top_available;
    }

    void verify(unsigned type, unsigned flags, bool skip, bool response_error = false,
                bool response_context_valid = true) {
        // Every neighbour has four encodings (available is bit 0, skipped bit 1).
        // Only encoding 1 contributes to the context index.
        unsigned index = (type == 0 || type == 5 ? 11 : 24) + ((flags & 3) == 1) + ((flags >> 2) == 1);
        request(type, flags);
        for (unsigned wait = 0; wait < 4; ++wait) {
            require(dut.lookup_valid && dut.lookup_index == index && !dut.mb_ready && !dut.cmd_valid,
                    "context lookup changed under backpressure");
            cycle();
        }
        dut.lookup_ready = 1;
        cycle();
        dut.lookup_ready = 0;
        require(dut.context_ready && !dut.lookup_valid && !dut.cmd_valid, "lookup did not retire once");
        cycle();
        require(dut.context_ready && !dut.cmd_valid, "command issued before context response");
        dut.context_valid = 1;
        dut.context_state = address & 63;
        dut.context_mps = address & 1;
        cycle();
        dut.context_valid = 0;
        dut.context_state ^= 63;
        dut.context_mps = !dut.context_mps;
        for (unsigned wait = 0; wait < 4; ++wait) {
            require(dut.cmd_valid && dut.cmd_mode == 0 && dut.cmd_state == (address & 63) &&
                    dut.cmd_mps == (address & 1) && !dut.context_ready && !dut.rsp_ready,
                    "context-coded command changed under backpressure");
            cycle();
        }
        dut.cmd_ready = 1;
        cycle();
        dut.cmd_ready = 0;
        require(dut.rsp_ready && !dut.cmd_valid && !dut.result_valid, "command did not retire once");
        cycle();
        require(dut.rsp_ready && !dut.result_valid, "result issued before CABAC response");
        const unsigned next_state = (address + 17) & 63;
        const bool next_mps = !(address & 1);
        dut.rsp_valid = 1;
        dut.rsp_bin = skip;
        dut.rsp_context_valid = response_context_valid;
        dut.rsp_state = next_state;
        dut.rsp_mps = next_mps;
        dut.rsp_error = response_error;
        cycle();
        dut.rsp_valid = 0;
        dut.rsp_bin = !skip;
        dut.rsp_state ^= 63;
        dut.rsp_mps = !next_mps;
        const bool failed = response_error || !response_context_valid;
        for (unsigned wait = 0; wait < 5; ++wait) {
            require_result(!failed && skip, failed, failed ? 0 : next_state, !failed && next_mps);
            require(dut.result_context_index == index, "context index changed under result backpressure");
            cycle();
        }
        consume_result();
    }

    void reject(unsigned type) {
        request(type, 0);
        require_result(false, true, 0, false);
        consume_result();
    }

    void reset_in_flight() {
        request(0, 0);
        require(dut.lookup_valid, "missing context read before reset");
        reset();
        request(2, 0);
        require(dut.result_valid, "missing rejected result before reset");
        reset();
        verify(1, 5, true);
    }
};
}

int main() {
    try {
        Test test;
        test.reset();
        for (unsigned type : {0, 1, 5, 6})
            for (unsigned flags = 0; flags < 16; ++flags)
                for (bool skip : {false, true})
                    test.verify(type, flags, skip);
        for (unsigned type = 0; type < 16; ++type)
            if (type != 0 && type != 1 && type != 5 && type != 6)
                test.reject(type);
        test.verify(0, 0, true, true);
        test.verify(1, 0, true, false, false);
        test.reset_in_flight();
        std::cout << "PASS 128 P/B context/decision cases, 12 unsupported types, 2 failed responses, 2 resets\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
