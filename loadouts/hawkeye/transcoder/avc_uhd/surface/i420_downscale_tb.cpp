#include "Vavc_uhd_i420_downscale.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned width = 3840, height = 2160, luma_bytes = width * height;
constexpr unsigned frame_bytes = luma_bytes * 3 / 2, scaled_bytes = frame_bytes / 4;
constexpr unsigned beats_per_frame = frame_bytes / 32, mb_columns = width / 16;
constexpr unsigned chunks_per_frame = mb_columns * (height / 16) * 12;
constexpr unsigned first_slot = 510;
constexpr uint64_t first_base = uint64_t{first_slot} << 24;
using Image = std::vector<uint8_t>;
using Beat = std::array<uint32_t, 8>;

void require(bool valid, const char *message) {
    if (!valid) throw std::runtime_error(message);
}

void tick(Vavc_uhd_i420_downscale &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

Image load(const char *path) {
    Image bytes(frame_bytes);
    std::ifstream input(path, std::ios::binary);
    require(bool(input.read(reinterpret_cast<char *>(bytes.data()), bytes.size())) && input.peek() == EOF,
            "input must be a single UHD I420 picture");
    return bytes;
}

void offer_chunk(Vavc_uhd_i420_downscale &dut, const Image &source, unsigned chunk) {
    const auto block = chunk / 12;
    const auto kind = chunk % 12;
    const bool chroma = kind >= 4;
    const unsigned side = chroma ? 4 : 8;
    const unsigned stride = chroma ? width / 2 : width;
    const unsigned plane = chroma ? luma_bytes + (kind >= 8 ? luma_bytes / 4 : 0) : 0;
    const unsigned x = (block % mb_columns * 2 + kind % 2) * side;
    const unsigned y = (block / mb_columns * 2 + kind / 2 % 2) * side;
    dut.chunk_index = kind;
    dut.chunk_last = kind == 11;
    for (unsigned word = 0; word < 16; ++word) dut.chunk_pixels[word] = 0;
    for (unsigned row = 0; row < side; ++row)
        for (unsigned col = 0; col < side; ++col) {
            const unsigned i = row * side + col;
            dut.chunk_pixels[i / 4] |= uint32_t(source[plane + (y + row) * stride + x + col]) << (8 * (i % 4));
        }
}

uint8_t average(const Image &input, unsigned index) {
    const bool chroma = index >= luma_bytes / 4;
    const unsigned plane_size = chroma ? luma_bytes / 16 : luma_bytes / 4;
    const unsigned plane = chroma ? luma_bytes + ((index - luma_bytes / 4) / plane_size) * (luma_bytes / 4) : 0;
    const unsigned pixel = chroma ? (index - luma_bytes / 4) % plane_size : index;
    const unsigned stride = chroma ? width / 2 : width;
    const unsigned offset = plane + 2 * (pixel / (stride / 2) * stride + pixel % (stride / 2));
    return (input[offset] + input[offset + 1] + input[offset + stride] + input[offset + stride + 1] + 2) / 4;
}

struct Memory {
    struct WriteResponse { unsigned slot, due; };
    struct ReadBurst { unsigned slot, address, progress, due; };
    const std::array<Image, 2> &source;
    std::array<Image, 2> bytes{Image(frame_bytes), Image(frame_bytes)};
    std::array<std::vector<bool>, 2> written{std::vector<bool>(beats_per_frame), std::vector<bool>(beats_per_frame)};
    std::array<unsigned, 2> committed{}, write_replies{}, read_replies{};
    std::deque<WriteResponse> b_queue;
    std::deque<ReadBurst> r_queue;
    bool have_aw = false, have_w = false;
    uint64_t aw = 0;
    Beat data{};
    bool bad_second_write;
    unsigned peak_b = 0, peak_r = 0;

    Memory(const std::array<Image, 2> &pictures, bool write_fault)
        : source(pictures), bad_second_write(write_fault) {}

    void drive(Vavc_uhd_i420_downscale &dut, unsigned cycle) {
        const bool returns_read = !r_queue.empty() && cycle >= r_queue.front().due && cycle % 15 >= 3;
        dut.awready = !have_aw && cycle % 13 >= 2;
        dut.wready = !have_w && cycle % 17 >= 2 && !returns_read;
        dut.bvalid = !b_queue.empty() && cycle >= b_queue.front().due;
        dut.bresp = dut.bvalid && bad_second_write && b_queue.front().slot == 1 && !write_replies[1] ? 2 : 0;
        dut.bid = 0;
        dut.arready = r_queue.size() < 4 && cycle % 19 >= 3;
        dut.rvalid = returns_read;
        if (!returns_read) return;
        const auto &burst = r_queue.front();
        const auto offset = burst.address + burst.progress * 32;
        dut.rlast = burst.progress == 7;
        dut.rid = 2;
        dut.rresp = 0;
        for (unsigned word = 0; word < 8; ++word) {
            dut.rdata[word] = 0;
            for (unsigned byte = 0; byte < 4; ++byte)
                dut.rdata[word] |= uint32_t(bytes[burst.slot][offset + word * 4 + byte]) << (byte * 8);
        }
    }

    void advance(Vavc_uhd_i420_downscale &dut, unsigned cycle) {
        if (dut.bvalid && dut.bready) {
            ++write_replies[b_queue.front().slot];
            b_queue.pop_front();
        }
        if (dut.rvalid && dut.rready) {
            auto &burst = r_queue.front();
            ++read_replies[burst.slot];
            if (++burst.progress == 8) r_queue.pop_front();
        }
        if (dut.arvalid && dut.arready) {
            const auto slot = (dut.araddr - first_base) >> 24;
            const auto offset = unsigned(dut.araddr & 0xffffff);
            require(slot < 2 && write_replies[slot] == beats_per_frame,
                    "a scaler read escaped the complete DDR write fence");
            require(!(bad_second_write && slot == 1) && offset + 256 <= frame_bytes && dut.arlen == 7,
                    "the scaler read an invalid or failed slot");
            r_queue.push_back({unsigned(slot), offset, 0, cycle + 11 + cycle % 7});
            if (r_queue.size() > peak_r) peak_r = r_queue.size();
        }
        if (dut.awvalid && dut.awready) {
            aw = dut.awaddr;
            have_aw = true;
        }
        if (dut.wvalid && dut.wready) {
            require(dut.wstrb == UINT32_MAX, "I420 write omitted payload bytes");
            for (unsigned word = 0; word < 8; ++word) data[word] = dut.wdata[word];
            have_w = true;
        }
        if (!have_aw || !have_w) return;
        const auto slot = (aw - first_base) >> 24;
        const auto offset = unsigned(aw & 0xffffff);
        require(slot < 2 && offset % 32 == 0 && offset + 32 <= frame_bytes && !written[slot][offset / 32],
                "the writer addressed the same beat twice or escaped its slot");
        written[slot][offset / 32] = true;
        for (unsigned byte = 0; byte < 32; ++byte) {
            const auto actual = uint8_t(data[byte / 4] >> (8 * (byte % 4)));
            require(actual == source[slot][offset + byte], "a DDR write differed from the native raster");
            bytes[slot][offset + byte] = actual;
        }
        b_queue.push_back({unsigned(slot), cycle + 14 + cycle % 13});
        if (b_queue.size() > peak_b) peak_b = b_queue.size();
        ++committed[slot];
        have_aw = have_w = false;
    }
};

void run(Vavc_uhd_i420_downscale &dut, const std::array<Image, 2> &pictures, bool fault,
         const char *label, char **captures = nullptr) {
    Memory mem(pictures, fault);
    std::array<Image, 2> scaled;
    std::array<unsigned, 2> retired{};
    unsigned issued = 0, received = 0, chunk = chunks_per_frame, done_hold = 0, overlap = 0;
    bool tested_alias = false, held_chunk = false;
    for (unsigned cycle = 0; cycle < 12000000; ++cycle) {
        const bool alias_offer = issued == 1 && chunk == chunks_per_frame && !tested_alias && mem.peak_r > 0;
        dut.start_valid = issued < 2 && (issued == 0 || chunk == chunks_per_frame) && (issued == 0 || mem.peak_r > 0);
        dut.surface_slot = first_slot + (alias_offer ? 0 : issued);
        dut.surface_handle = 110 + issued;
        dut.chunk_valid = issued && chunk < chunks_per_frame && (held_chunk || cycle % 11 != 2);
        if (dut.chunk_valid) offer_chunk(dut, pictures[issued - 1], chunk);
        dut.done_ready = done_hold >= 3;
        dut.scaled_ready = cycle % 11 >= 3;
        mem.drive(dut, cycle);
        dut.eval();

        if (alias_offer) {
            require(!dut.start_ready, "the older scaler lease permitted the same slot to be overwritten");
            tested_alias = true;
        }
        if (dut.start_valid && dut.start_ready) {
            ++issued;
            chunk = 0;
        }
        held_chunk = dut.chunk_valid && !dut.chunk_ready;
        if (dut.chunk_valid && dut.chunk_ready) {
            ++chunk;
            if (issued == 2 && received == 0 && !mem.r_queue.empty()) ++overlap;
        }
        if (dut.scaled_valid && dut.scaled_ready) {
            auto &output = scaled[received];
            require(output.size() + 2 <= scaled_bytes && dut.scaled_last == (output.size() + 2 == scaled_bytes),
                    "scaled data extended beyond its picture fence");
            for (unsigned lane = 0; lane < 2; ++lane) {
                const auto value = uint8_t(dut.scaled_pixels >> (8 * lane));
                require(value == average(pictures[received], output.size()), "integrated scaled sample changed");
                output.push_back(value);
            }
        }
        mem.advance(dut, cycle);
        if (dut.done_valid) {
            const bool failed = received == 1 && fault;
            require(dut.done_handle == 110 + received && dut.done_error == failed,
                    "a later writer completion displaced the older scaler lease");
            require(mem.committed[received] == mem.write_replies[received] &&
                    mem.read_replies[received] == (failed ? 0 : beats_per_frame) &&
                    scaled[received].size() == (failed ? 0 : scaled_bytes), "completion lost its DDR or scaler fence");
            ++done_hold;
            if (dut.done_ready) {
                retired[received++] = cycle + 1;
                done_hold = 0;
            }
        }
        tick(dut);
        if (received != 2) continue;
        require(tested_alias && overlap > 0 && mem.peak_b == 8 && mem.peak_r == 4 &&
                mem.b_queue.empty() && mem.r_queue.empty(), "the overlap, credit or final drainage was not exercised");
        for (unsigned i = 0; captures && i < 2; ++i) {
            std::ofstream file(captures[i], std::ios::binary);
            file.write(reinterpret_cast<const char *>(scaled[i].data()), scaled[i].size());
            require(bool(file), "could not retain integrated scaled capture");
        }
        std::cout << label << ' ' << retired[0] << ' ' << retired[1] << ' ' << overlap << ' '
                  << mem.committed[0] << ' ' << mem.committed[1] << ' ' << mem.peak_b << ' ' << mem.peak_r << '\n';
        return;
    }
    throw std::runtime_error("the paired surface replay exceeded its cycle budget");
}
}

int main(int argc, char **argv) try {
    require(argc == 5, "usage: i420_downscale_tb NATIVE_B NATIVE_P OUTPUT_B OUTPUT_P");
    const std::array<Image, 2> pictures{load(argv[1]), load(argv[2])};
    Vavc_uhd_i420_downscale dut;
    dut.reset = 1;
    dut.start_valid = dut.chunk_valid = dut.chunk_error = dut.done_ready = dut.scaled_ready = 0;
    dut.awready = dut.wready = dut.bvalid = dut.arready = dut.rvalid = 0;
    tick(dut);
    dut.reset = 0;
    run(dut, pictures, true, "write-fault");
    run(dut, pictures, false, "same-instance-retry", argv + 3);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
