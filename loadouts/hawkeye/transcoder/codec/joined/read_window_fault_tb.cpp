#include "Vnv12_coding_unit_reader_window.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>

namespace {
constexpr uint64_t Luma = 0x2000000;
constexpr uint64_t Chroma = 0x2400000;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

void step(Vnv12_coding_unit_reader_window& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void begin_picture(Vnv12_coding_unit_reader_window& dut, uint64_t luma) {
    require(dut.cmd_ready, "reader is still busy");
    dut.luma_base = luma;
    dut.chroma_base = Chroma;
    dut.cmd_valid = 1;
    step(dut);
    dut.cmd_valid = 0;
}

void test_fault(Vnv12_coding_unit_reader_window& dut, bool late_last) {
    begin_picture(dut, Luma);
    dut.arready = 1;
    for (unsigned index = 0; index < 3; ++index) {
        dut.eval();
        require(dut.arvalid && dut.araddr == Luma + 1920 * index,
                "ordered prefetch request missing");
        step(dut);
    }

    // With three accepted reads still pending, hold a fourth address
    // across a bad response. It must still be accepted and drained.
    const uint64_t held_address = Luma + 1920 * 3;
    dut.arready = 0;
    dut.rvalid = 1;
    dut.rlast = !late_last;
    dut.rresp = late_last ? 0 : 2;
    dut.eval();
    require(dut.rready && dut.arvalid && dut.araddr == held_address, "expected simultaneous AR and R");
    step(dut);
    require(dut.arvalid && dut.araddr == held_address && !dut.done_valid && !dut.sample_valid,
            "bad reply lost the stalled address or published data");

    if (late_last) {
        dut.rlast = 1;
        step(dut);
        require(dut.arvalid && dut.araddr == held_address && !dut.done_valid,
                "late RLAST changed the held address");
    }
    dut.rvalid = 0;
    dut.rresp = 0;
    dut.arready = 1;
    step(dut);
    require(!dut.arvalid && dut.rready, "failed prefetch keeps issuing new addresses");

    dut.rvalid = 1;
    dut.rlast = 1;
    for (unsigned index = 0; index < 3; ++index) {
        dut.eval();
        require(dut.rready && !dut.sample_valid && !dut.done_valid, "completion before the accepted debt drained");
        step(dut);
    }
    dut.rvalid = 0;
    require(dut.done_valid && dut.done_status == 2 && !dut.rready && !dut.arvalid && !dut.sample_valid,
            "failed window did not retire as a single error");
    step(dut);
    require(dut.done_valid && !dut.cmd_ready, "report did not hold under backpressure");
    dut.done_ready = 1;
    step(dut);
    dut.done_ready = 0;
}
}

int main() try {
    Vnv12_coding_unit_reader_window dut;
    dut.clk = dut.cmd_valid = dut.arready = dut.rvalid = dut.rlast = dut.rresp = 0;
    dut.sample_ready = dut.done_ready = 0;
    dut.reset = 1;
    step(dut);
    dut.reset = 0;
    dut.eval();
    test_fault(dut, true);
    test_fault(dut, false);
    begin_picture(dut, Luma + 32);
    require(dut.arvalid && dut.araddr == Luma + 32, "next picture inherited the failed window");
    std::cout << "PCM_READ_WINDOW_FAULTS_PASS late_last=1 response_error=1 stalled_ar_preserved=2 accepted_reads_drained=8\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
