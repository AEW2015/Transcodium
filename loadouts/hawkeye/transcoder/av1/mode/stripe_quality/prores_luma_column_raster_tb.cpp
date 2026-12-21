#include "Vprores_luma_column_raster.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>

static constexpr unsigned Width = 3840, Height = 2160, RowsPerGroup = 16;
static constexpr unsigned GroupWords = Width * RowsPerGroup / 8;
static constexpr unsigned FrameWords = Width * Height / 8;
static constexpr unsigned TestedWords = FrameWords + 2 * GroupWords;

static void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

static void tick(Vprores_luma_column_raster& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static uint8_t sample(unsigned x, unsigned y, unsigned frame) {
    return uint8_t(((45 * x + 61 * y + 9 * (x ^ y) + 53 * frame) % 220) + 16);
}

static void column(Vprores_luma_column_raster& dut, unsigned ordinal, unsigned phase) {
    const unsigned withinGroup = ordinal % GroupWords;
    const unsigned block = (withinGroup % 32) / 8;
    const unsigned x = 16 * (withinGroup / 32) + 8 * (block % 2) + withinGroup % 8;
    const unsigned y = RowsPerGroup * ((ordinal % FrameWords) / GroupWords) + 8 * (block / 2);
    dut.in_x = x;
    dut.in_y = y;
    dut.in_count = 8;
    dut.in_data = 0;
    for (unsigned row = 0; row < 8; ++row)
        dut.in_data |= uint64_t(sample(x, y + row, phase + ordinal / FrameWords)) << (row * 8);
}

static uint64_t raster(unsigned ordinal) {
    const unsigned first = (ordinal % FrameWords) * 8;
    uint64_t word = 0;
    for (unsigned lane = 0; lane < 8; ++lane)
        word |= uint64_t(sample(first % Width + lane, first / Width, ordinal / FrameWords)) << (lane * 8);
    return word;
}

static void reset(Vprores_luma_column_raster& dut) {
    dut.rst = 1;
    dut.in_valid = 0;
    dut.out_ready = 0;
    tick(dut);
    require(!dut.in_ready && !dut.out_valid && !dut.out_last, "port remained active during reset");
    dut.rst = 0;
    dut.eval();
    require(dut.in_ready && !dut.out_valid && !dut.fault, "reset preserved old slot ownership");
}

int main() try {
    Vprores_luma_column_raster dut;
    dut.clk = 0;
    reset(dut);

    // Occupy both groups and leave a raster word stalled before resetting.
    dut.in_valid = 1;
    for (unsigned word = 0; word < 2 * GroupWords; ++word) {
        column(dut, word, 7);
        dut.eval();
        require(dut.in_ready, "ping-pong accepted fewer than two complete groups");
        tick(dut);
    }
    require(!dut.in_ready && dut.out_valid && !dut.fault, "full reset precondition was not reached");
    reset(dut);

    // Reject a first column with the wrong coordinate and recover by reset.
    dut.in_valid = 1;
    column(dut, 1, 7);
    dut.eval();
    require(dut.in_ready, "wrong coordinate test did not reach the input handshake");
    tick(dut);
    require(dut.fault && !dut.in_ready && !dut.out_valid, "wrong initial coordinate was accepted as data");
    reset(dut);

    unsigned sent = 0, retired = 0, cycle = 0, inputStalls = 0, outputStalls = 0;
    unsigned concurrent = 0, frameMarkers = 0;
    bool heldInput = false, heldOutput = false, heldLast = false;
    uint64_t heldPixels = 0;
    while (retired < TestedWords) {
        require(cycle < TestedWords * 4, "raster replay timed out");
        if (!heldInput) {
            dut.in_valid = sent < TestedWords && cycle % 17 < 13;
            if (dut.in_valid) column(dut, sent, 0);
        }
        dut.out_ready = cycle % 29 < 18;
        dut.eval();
        require(!dut.fault, "valid native columns tripped the shape check");
        const bool write = dut.in_ready && dut.in_valid;
        const bool read = dut.out_ready && dut.out_valid;
        heldInput = dut.in_valid && !dut.in_ready;
        if (heldOutput) require(dut.out_valid && dut.out_pixels == heldPixels && dut.out_last == heldLast,
                                "stalled raster output changed");
        if (dut.out_valid) {
            require(dut.out_pixels == raster(retired), "transposed raster pixels differ");
            require(bool(dut.out_last) == (retired == FrameWords - 1), "frame marker moved");
        }
        heldOutput = dut.out_valid && !dut.out_ready;
        if (heldOutput) {
            heldPixels = dut.out_pixels;
            heldLast = dut.out_last;
            ++outputStalls;
        }
        if (read) {
            ++retired;
            frameMarkers += dut.out_last;
        }
        sent += write;
        inputStalls += heldInput;
        concurrent += write && read;
        ++cycle;
        tick(dut);
    }
    dut.in_valid = 0;
    dut.out_ready = 1;
    for (unsigned drain = 0; drain < 16; ++drain) {
        tick(dut);
        require(!dut.out_valid && !dut.out_last, "spurious output after two complete groups in picture two");
    }
    require(sent == TestedWords && inputStalls && outputStalls && concurrent && frameMarkers == 1,
            "native coordinate, simultaneous ownership or stall coverage was incomplete");
    std::cout << "PRORES_LUMA_RASTER_EXACT width=" << Width << " height=" << Height << " input_columns=" << sent
              << " raster_pixels=" << retired * 8 << " frame_markers=" << frameMarkers << " clocks=" << cycle
              << " input_stalls=" << inputStalls << " output_stalls=" << outputStalls << " concurrent=" << concurrent
              << " reset_full=1 bad_coordinate_rejected=1\n";
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
