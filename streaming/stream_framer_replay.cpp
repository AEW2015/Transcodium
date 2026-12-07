#include "Vstream_framer.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

double sc_time_stamp() { return 0; }

void tick(Vstream_framer& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

uint32_t word(const uint8_t* data, unsigned count) {
    uint32_t value = 0;
    for (unsigned index = 0; index < count; ++index)
        value |= uint32_t(data[index]) << (8 * index);
    return value;
}

void replay(Vstream_framer& dut, std::istream& input, std::ostream& framed) {
    uint64_t total_cycles = 0;
    unsigned packets = 0;
    std::array<uint8_t, 28> descriptor;
    while (input.read(reinterpret_cast<char*>(descriptor.data()), descriptor.size())) {
        const uint32_t payload_size = word(descriptor.data() + 24, 4);
        if (payload_size == 0 || payload_size > 16 * 1024 * 1024)
            throw std::runtime_error("invalid replay payload length");
        std::vector<uint8_t> payload(payload_size);
        if (!input.read(reinterpret_cast<char*>(payload.data()), payload.size()))
            throw std::runtime_error("truncated replay payload");
        if (descriptor[0] > 12 || descriptor[1] > 3 || descriptor[2] > 127 || descriptor[3] != 0)
            throw std::runtime_error("invalid replay descriptor");
        if (!dut.request_ready)
            throw std::runtime_error("framer did not retire the previous request");
        dut.mode = descriptor[0];
        dut.marker = descriptor[1] & 1;
        dut.frame_id = (descriptor[1] >> 1) & 1;
        dut.payload_type = descriptor[2];
        dut.size = word(descriptor.data() + 4, 2);
        dut.sequence_number = word(descriptor.data() + 6, 2);
        dut.row = word(descriptor.data() + 8, 2);
        dut.offset = word(descriptor.data() + 10, 2);
        dut.timestamp = word(descriptor.data() + 12, 4);
        dut.stream_id = word(descriptor.data() + 16, 4);
        dut.extra = word(descriptor.data() + 20, 4);
        dut.request_valid = 1;
        tick(dut);
        dut.request_valid = 0;
        ++total_cycles;
        if (dut.rejected)
            throw std::runtime_error("RTL rejected the replay descriptor");
        uint32_t sent = 0;
        bool last = false;
        std::vector<uint8_t> output;
        for (uint32_t cycles = 0; !dut.request_ready; ++cycles) {
            if (cycles > payload_size + 512)
                throw std::runtime_error("RTL did not finish the replay descriptor");
            dut.input_valid = sent < payload_size;
            dut.input_data = dut.input_valid ? payload[sent] : 0;
            dut.eval();
            if (dut.input_valid && dut.input_ready)
                ++sent;
            if (dut.output_valid) {
                if (last || bool(dut.output_first) != output.empty())
                    throw std::runtime_error("incorrect frame delimiter");
                output.push_back(dut.output_data);
                last = dut.output_last;
            }
            tick(dut);
            ++total_cycles;
        }
        dut.input_valid = 0;
        if (sent != payload_size || !last)
            throw std::runtime_error("wrong replay payload count");
        for (unsigned i = 0; i < 4; ++i)
            framed.put(char(output.size() >> (8 * i)));
        framed.write(reinterpret_cast<const char*>(output.data()), output.size());
        ++packets;
    }
    if (!input.eof() || input.gcount() || !framed)
        throw std::runtime_error("replay file I/O error");
    std::cout << packets << ' ' << total_cycles << '\n';
}

int main(int argc, char** argv) {
    if (argc != 3)
        return 2;
    try {
        std::ifstream input(argv[1], std::ios::binary);
        std::ofstream output(argv[2], std::ios::binary);
        if (!input || !output)
            throw std::runtime_error("cannot open replay files");
        Vstream_framer dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.output_ready = 1;
        dut.eval();
        replay(dut, input, output);
        output.close();
        if (!output)
            throw std::runtime_error("cannot finish replay output file");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
