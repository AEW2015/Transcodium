#include "Vdma_bench_wide.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <stdexcept>
#include <vector>

using namespace std;

static constexpr unsigned WORDS = 783360, RESULT = 131072;
static constexpr unsigned H2C = 0x83400000, C2H = 0x22800000, REQ = 0x1807;

static uint32_t flip(uint32_t x) {
    return (x << 24) | ((x & 0xff00) << 8) | ((x >> 8) & 0xff00) | (x >> 24);
}

static vector<uint32_t> read_frame(const char *path) {
    ifstream stream(path, ios::binary);
    vector<uint32_t> frame(WORDS);
    for (auto &word : frame) {
        for (unsigned byte = 0; byte < 4; ++byte) {
            int value = stream.get();
            if (value == char_traits<char>::eof()) throw runtime_error("short DMA input");
            word |= static_cast<uint32_t>(value) << (8*byte);
        }
    }
    if (stream.get() != char_traits<char>::eof()) throw runtime_error("long DMA input");
    return frame;
}

struct Bench {
    Vdma_bench_wide d;
    vector<uint32_t> input;
    vector<uint32_t> result;
    unsigned reads = 0, writes = 0, returned = 0, left = 0;
    unsigned fence = 0, ticks = 0, reordered = 0, stalls = 0;
    bool got_fence = false, ret_credit = false, accepted = false;
    array<int, 16> pending{};
    uint32_t first = 0;

    explicit Bench(const char *input_path) : input(read_frame(input_path)) {
        result.reserve(RESULT);
        pending.fill(-1);
    }

    void fail(const char *s) {
        fprintf(stderr, "%s ticks=%u reads=%u returned=%u writes=%u status=%x\n",
                s, ticks, reads, returned, writes, d.bar_read_data);
        exit(1);
    }

    void step() {
        d.clk = 0;
        d.codec_clk = (ticks % 3) == 1;
        d.tx_ready = (ticks % 5) != 0;
        d.credit_return = ret_credit;
        d.credit_nh = d.credit_init ? 16 : 1;
        ret_credit = false;
        d.eval();
        accepted = d.rx_valid && d.rx_ready;
        if (d.tx_valid && !d.tx_ready) stalls++;
        if (d.rst_n && d.tx_valid && d.tx_ready) {
            auto &x = d.tx_data;
            if (left) {
                if (d.tx_sop || bool(d.tx_eop) != (left <= 4))
                    fail("write body framing");
                for (unsigned j = 0; j < 4 && left; j++, left--) {
                    uint32_t v = x[j];
                    result.push_back(v);
                    writes++;
                }
            } else {
                unsigned addr = flip(x[2]), tag = (x[1] >> 16) & 255;
                if (!d.tx_sop || (x[1] & 65535) != REQ) fail("header requester");
                if (x[0] == 0x20000000) {
                    if (!d.tx_eop || addr != H2C + 4 * reads || tag >= 16 ||
                        pending[tag] >= 0 || reads >= WORDS)
                        fail("read request");
                    pending[tag] = reads;
                    reads += 32;
                    ret_credit = true;
                } else if (x[0] == 0x20000040) {
                    if (d.tx_eop || addr != C2H + 4 * writes || writes >= RESULT)
                        fail("write request");
                    uint32_t v = x[3];
                    if (!writes) first = v;
                    result.push_back(v);
                    writes++;
                    left = 31;
                } else if (x[0] == 0x01000000) {
                    if (!d.tx_eop || tag != 31 || addr != C2H || writes != RESULT ||
                        reads != WORDS || returned != reads)
                        fail("fence");
                    fence++;
                    ret_credit = true;
                } else {
                    fail("unknown header");
                }
            }
        }
        if (d.bar_addr == 1 && (d.bar_read_data & 0xf0)) fail("status error");
        if (d.bar_addr == 1 && (d.bar_read_data & 2) && !got_fence)
            fail("early DONE");
        d.clk = 1;
        d.eval();
        ticks++;
        if (ticks > 60000000) fail("timeout");
    }

    void put(unsigned a, uint32_t v) {
        d.bar_addr = a;
        d.bar_write_data = v;
        d.bar_write = 1;
        step();
        d.bar_write = 0;
        step();
    }

    void expect(unsigned a, uint32_t v) {
        d.bar_addr = a;
        step();
        if (d.bar_read_data != v) fail("BAR mismatch");
    }

    uint32_t sample(unsigned off) {
        return off == WORDS ? first : input.at(off);
    }

    void beat(array<uint32_t, 4> b, bool sop, bool eop) {
        for (int i = 0; i < 4; i++) d.rx_data[i] = b[i];
        d.rx_sop = sop;
        d.rx_eop = eop;
        d.rx_valid = 1;
        do {
            step();
        } while (!accepted);
        d.rx_valid = 0;
        d.rx_sop = d.rx_eop = 0;
    }

    void complete(unsigned tag, unsigned off, unsigned n, unsigned remain) {
        array<uint32_t, 4> b = {(n << 24) | 0x4a, (remain & 63) << 26,
                                ((off & 31) << 26) | (tag << 16) | REQ,
                                sample(tag == 31 ? WORDS : off)};
        beat(b, true, n == 1);
        for (unsigned i = 1; i < n; i += 4) {
            b.fill(0xbad0feed);
            for (unsigned j = 0; j < 4 && i + j < n; j++) b[j] = sample(off + i + j);
            beat(b, false, i + 4 >= n);
        }
    }

    void run() {
        expect(1, 0);
        expect(0, 0x3743504c);
        expect(9, 16);
        put(14, 1);
        expect(14, 1);
        for (int i = 0; i < 40; i++) step();
        expect(14, 0);
        put(12, 0xffff0000);
        put(13, 0x34567890);
        put(2, C2H);
        put(3, H2C);
        put(4, WORDS * 4);
        put(5, (0x0718u << 16) | (16u << 3));
        for (int i = 0; i < 4; i++) step();
        put(8, 1);
        d.bar_addr = 1;
        while (reads < 16 * 32) step();
        while (returned < WORDS) {
            int t = -1;
            for (int i = 15; i >= 0; i--) {
                if (pending[i] >= 0) {
                    t = i;
                    break;
                }
            }
            if (t < 0) {
                step();
                continue;
            }
            unsigned off = pending[t];
            if (off != returned) reordered++;
            if ((off / 32) & 1) {
                complete(t, off, 16, 32);
                returned += 16;
                complete(t, off + 16, 16, 16);
                returned += 16;
            } else {
                complete(t, off, 32, 32);
                returned += 32;
            }
            pending[t] = -1;
        }
        while (!fence) step();
        for (int i = 0; i < 23; i++) step();
        expect(1, 1);
        complete(31, 0, 1, 1);
        got_fence = true;
        for (int i = 0; i < 40; i++) step();
        expect(1, 2);
        expect(6, RESULT);
        expect(7, WORDS);
        expect(12, 0xffff0000);
        expect(13, 0x34567890);
        if (!reordered || !stalls) fail("missing reorder or stall coverage");
        fprintf(stderr, "PASS frame 0 cycles %u reordered %u stalls %u\n",
                ticks, reordered, stalls);
    }
    void save(const char *path) {
        if (result.size() != RESULT || result[RESULT-4] != 0x37525043 ||
            result[RESULT-2] || result[RESULT-1])
            fail("envelope trailer");
        unsigned end = result[RESULT-3];
        if (end < 64 || end > 4*RESULT-16 || (end-64) % 136)
            fail("envelope length");
        unsigned footer = (end-64)/4;
        if (result[footer] != 0xffff0000 || result[footer+1] != 0x34567890 ||
            result[footer+4] != 250000000 || result[footer+5] != 15 ||
            result[footer+10] != 0x38525051 || result[footer+11] != 64 ||
            result[footer+14] != 0x37515642 || result[footer+15] != 0x78707860)
            fail("quad footer or quantizers");

        array<unsigned, 4> records{};
        for (unsigned offset = 0; offset < footer; offset += 34) {
            unsigned tag = result[offset];
            if (tag < 1 || tag > 4 || result[offset+1])
                fail("quad tile record tag");
            records[tag-1]++;
        }
        for (unsigned lane = 0; lane < 4; ++lane) {
            unsigned bytes = result[footer+6+lane];
            if (bytes == 0 || bytes > 4*RESULT || records[lane] != (bytes+127)/128)
                fail("quad tile length");
            printf("lane %u: %u tile bytes\n", lane, bytes);
        }

        ofstream output(path, ios::binary | ios::trunc);
        for (uint32_t word : result) {
            for (unsigned byte = 0; byte < 4; ++byte)
                output.put(static_cast<char>((word >> (8*byte)) & 255));
        }
        output.close();
        if (!output) fail("write envelope file");
    }

};

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s INPUT_TILED OUTPUT_ENVELOPE\n", argv[0]);
        return 2;
    }
    Verilated::threadContextp()->threads(1);
    Bench b(argv[1]);
    b.d.rst_n = 0;
    b.d.credit_reset_n = 0;
    for (int i = 0; i < 8; i++) b.step();
    b.d.rst_n = 1;
    b.d.credit_reset_n = 1;
    b.d.credit_init = 1;
    b.step();
    b.d.credit_init = 0;
    for (int i = 0; i < 10; i++) b.step();
    b.run();
    b.save(argv[2]);
    b.d.final();
    return 0;
}
