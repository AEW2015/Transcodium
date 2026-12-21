#include "Vavc_uhd_reference_pictures.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

void tick(Vavc_uhd_reference_pictures& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

using Fields = std::array<int64_t, 7>;

Fields plan(const Vavc_uhd_reference_pictures& dut) {
    return {dut.plan_tag, dut.plan_error, dut.plan_list_valid,
            dut.plan_l0_surface, static_cast<int32_t>(dut.plan_l0_poc),
            dut.plan_l1_surface, static_cast<int32_t>(dut.plan_l1_poc)};
}

Fields report(const Vavc_uhd_reference_pictures& dut) {
    return {dut.report_tag, dut.report_status, dut.report_surface, dut.report_published,
            dut.report_retired_valid, dut.report_retired0, dut.report_retired1};
}

void reset(Vavc_uhd_reference_pictures& dut) {
    dut.reset = 1;
    dut.in_valid = dut.done_valid = dut.plan_ready = dut.report_ready = 0;
    tick(dut);
    dut.reset = 0;
    dut.eval();
    check(dut.in_ready && !dut.done_ready && !dut.plan_valid && !dut.report_valid, "reset did not clear the transaction");
}

void submit(Vavc_uhd_reference_pictures& dut, const std::vector<int64_t>& cmd, unsigned stalls) {
    check(cmd.size() == 13, "wrong plan vector length");
    check(dut.in_ready, "picture request backpressured while idle");
    dut.in_valid = 1;
    dut.in_tag = cmd[0];
    dut.in_surface = cmd[1];
    dut.in_frame_num = cmd[2];
    dut.in_poc = cmd[3];
    dut.in_slice = cmd[4];
    dut.in_reference = cmd[5] & 1;
    dut.in_idr = (cmd[5] >> 1) & 1;
    dut.in_profile_ok = (cmd[5] >> 2) & 1;
    tick(dut);
    dut.in_valid = 0;
    Fields expected{cmd[0], cmd[6], cmd[7], cmd[8], cmd[9], cmd[10], cmd[11]};
    check(dut.plan_valid && !dut.in_ready && !dut.done_ready && !dut.report_valid, "wrong plan phase");
    check(plan(dut) == expected, "list selection or request error differs");
    for (unsigned i = 0; i < stalls; ++i) {
        dut.in_poc = ~dut.in_poc;
        tick(dut);
        check(dut.plan_valid && plan(dut) == expected && !dut.in_ready && !dut.done_ready, "stalled plan changed");
    }
    dut.plan_ready = 1;
    tick(dut);
    dut.plan_ready = 0;
    check(!dut.plan_valid && !dut.report_valid && dut.in_ready == cmd[6] && dut.done_ready == !cmd[6],
          "unexpected phase after plan delivery");
    if (!cmd[6]) {
        for (unsigned i = 0; i < static_cast<unsigned>(cmd[12]) + stalls; ++i) {
            tick(dut);
            check(dut.done_ready && !dut.in_ready && !dut.report_valid && !dut.plan_valid,
                  "an unfenced interval changed transaction state");
        }
    }
}

void finish(Vavc_uhd_reference_pictures& dut, const std::vector<int64_t>& cmd, unsigned stalls) {
    check(cmd.size() == 10, "wrong completion vector length");
    check(dut.done_ready && !dut.in_ready, "completion backpressured while decode active");
    dut.done_valid = 1;
    dut.done_tag = cmd[0];
    dut.done_success = cmd[1];
    dut.done_fenced = cmd[2];
    tick(dut);
    dut.done_valid = 0;
    Fields expected{cmd[0], cmd[3], cmd[4], cmd[5], cmd[6], cmd[7], cmd[8]};
    // Two retired handles are unordered. A single retired handle uses lane 0.
    const auto observed = report(dut);
    if (observed[4] == 3 && observed[5] == expected[6] && observed[6] == expected[5]) {
        std::swap(expected[5], expected[6]);
    }
    check(dut.report_valid && observed == expected && !dut.in_ready && !dut.done_ready,
          "fence status, publication or retirement differs");
    for (unsigned i = 0; i < stalls; ++i) {
        dut.done_tag = ~dut.done_tag;
        tick(dut);
        check(dut.report_valid && report(dut) == observed && !dut.in_ready && !dut.done_ready, "stalled report changed");
    }
    dut.report_ready = 1;
    tick(dut);
    dut.report_ready = 0;
    check(!dut.report_valid && dut.done_ready == cmd[9] && dut.in_ready == !cmd[9], "wrong phase after completion");
}
}

int main(int argc, char** argv) try {
    if (argc != 3) throw std::runtime_error("expected vectors file and stall selector");
    std::ifstream vectors(argv[1]);
    check(static_cast<bool>(vectors), "could not open vectors file");
    const unsigned stalled = std::stoi(argv[2]);
    Vavc_uhd_reference_pictures dut;
    reset(dut);
    unsigned line = 0, plans = 0, fences = 0;
    for (std::string row; std::getline(vectors, row);) {
        ++line;
        if (row == "X") {
            reset(dut);
            continue;
        }
        std::istringstream data(row);
        char opcode{};
        data >> opcode;
        std::vector<int64_t> fields;
        for (int64_t field; data >> field;) fields.push_back(field);
        const unsigned hold = stalled ? (line * 17) % 7 : 0;
        try {
            if (opcode == 'P') {
                submit(dut, fields, hold);
                ++plans;
            } else if (opcode == 'F') {
                finish(dut, fields, hold);
                ++fences;
            } else {
                throw std::runtime_error("unknown vector opcode");
            }
        } catch (const std::exception& error) {
            throw std::runtime_error("vector " + std::to_string(line) + ": " + error.what());
        }
    }
    check(dut.in_ready && !dut.plan_valid && !dut.report_valid, "vectors ended with an active transaction");
    std::cout << "AVC_REFERENCE_PASS plans=" << plans << " completion_events=" << fences << " stalled=" << stalled << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
