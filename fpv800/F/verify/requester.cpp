#include "Vprobe.h"
#include "verilated.h"

// Adapted from Transcodium's LPC7 requester test, B board variant.
#include <cstring>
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
    Vprobe d;
    vector<uint32_t> input;
    vector<uint32_t> result;
    unsigned reads = 0, writes = 0, returned = 0, left = 0;
    unsigned fence = 0, ticks = 0, reordered = 0, stalls = 0;
    bool got_fence = false, ret_credit = false, accepted = false;
    array<int, 16> pending{};
    uint32_t first = 0;
    vector<array<uint32_t,4>> previous, current;
    unsigned choice=0;
    unsigned old_reads=0, read_holds=0;
    unsigned in_stalls=0, in_count=0, sink_count=0, ring_stalls=0;
    unsigned first_offer=0,first_input=0,end_input=0,first_output=0,end_sink=0,first_payload=0;
    unsigned prefix_beats=0, pad=0, prefix=0, origin=0;
    bool reading=false, watching=false, held=false;
    array<uint32_t,4> held_data{};
    void observe() {
        if (!watching) return;
        if (d.ring_wait) ++ring_stalls;
        if (d.first_ok && sink_count < 96+pad) fail("early first-record approval");
        if (d.frame_ok && sink_count != WORDS) fail("early payload approval");
        if (d.sink_fire) {
            ++sink_count;
            if (d.sink_last) end_sink=ticks-origin;
        }
        if (d.valid) {
            if (d.lane_fault) fail("offered output after fault");
            if (!first_offer) first_offer=ticks-origin;
            if (!d.first_ok) fail("unvalidated result");
            if (d.prefix_active) {
                if (d.qdata || d.packet_end) fail("nonzero prefix");
                if (d.ready) ++prefix_beats;
            } else {
                if (prefix_beats!=prefix || !d.frame_ok || !end_sink) fail("early payload");
                if (!first_payload) first_payload=ticks-origin;
            }
        }
        if (!d.lane_fault && held && (!d.rd_valid || memcmp(&d.rd_data[0],held_data.data(),16))) fail("old LAST changed under stall");
        held=d.rd_valid && !d.rd_ready;
        if (held) { memcpy(held_data.data(), &d.rd_data[0],16); ++read_holds; }
        if (d.rd_valid && d.rd_ready) {
            static const int dx[]={0,-1,1,0,0,-1,1,-1,1},dy[]={0,0,0,-1,1,-1,-1,1,1};
            if (!reading || old_reads>=previous.size() || d.selected>8) fail("bad motion replay");
            if (!(old_reads%17)) choice=d.selected;
            if (choice!=d.selected) fail("unstable vector");
            int b=old_reads/17, cols=previous.size()==16320?10:14;
            int x=4*(b/16%cols)+(b&1)+((b&4)>>1)+dx[choice];
            int y=4*(b/16/cols)+((b&2)>>1)+((b&8)>>2)+dy[choice];
            if(x<0 || y<0 || x>=cols*4 || y>=(cols==10?24:32))fail("bad destination");
            unsigned idx=(y/4*cols+x/4)*16+(x&1)+(y&1)*2+(x&2)*2+(y&2)*4;
            if (idx*17>=previous.size() ||
                memcmp(&d.rd_data[0],previous[17*idx+old_reads%17].data(),16)) fail("wrong LAST read");
            ++old_reads;
        }
        if (d.wr_valid && d.wr_ready) {
            if (reading && current.size()>=old_reads) fail("overwrite before read");
            current.emplace_back();
            memcpy(current.back().data(), &d.wr_data[0],16);
        }
    }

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
        // Sample handshakes immediately before the codec rising edge.
        if (ticks%3==1) observe();
        d.clk = 0;
        d.codec_clk = (ticks % 3) == 1;
        d.tx_ready = (ticks % 5) != 0 && ticks%509 >= 37;
        d.credit_return = ret_credit;
        d.credit_nh = d.credit_init ? 16 : 1;
        ret_credit = false;
        d.eval();
        if (watching) {
            if (d.in_wait) ++in_stalls;
            if (d.in_fire) {
                if (!first_input) first_input=ticks-origin;
                ++in_count;
                if (d.in_last) end_input=ticks-origin;
            }
        }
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
                    if (!writes) { first = v; first_output=ticks-origin; }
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
        if (d.bar_addr == 1 && (d.bar_read_data & 0xf0)) {
            if (got_fence || fence || first_payload || writes>2*prefix) fail("payload escaped rejected frame");
            for (auto x:result) if (x) fail("nonzero result on failure");
            fail("status error");
        }
        if (d.bar_addr == 1 && (d.bar_read_data & 2) && !got_fence)
            fail("early DONE");
        d.clk = 1;
        d.eval();
        ticks++;
        if (ticks > 300000000) fail("timeout");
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

    void run(bool first_run, bool reset, uint64_t fid) {
        unsigned base=ticks;
        reads=writes=returned=left=fence=reordered=stalls=0;
        got_fence=false;
        result.clear();
        pending.fill(-1);
        if (first_run) {
            expect(1, 0);
            expect(0, 0x3743504c);
            expect(9, 16);
        }
        if (reset || first_run) {
        previous.clear();
        put(14, 1);
        expect(14, 1);
        for (int i = 0; i < 40; i++) step();
        expect(14, 0);
        }
        old_reads=read_holds=0;
        origin=base;
        first_offer=first_input=end_input=first_output=end_sink=first_payload=0;
        in_stalls=in_count=sink_count=ring_stalls=prefix_beats=0;
        watching=true;
        held=false;
        reading=!(fid>>61 & 1);
        current.clear();
        put(12, uint32_t(fid));
        put(13, uint32_t(fid>>32));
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
        expect(12,uint32_t(fid));
        expect(13,uint32_t(fid>>32));
        if (!reordered || !stalls) fail("missing reorder or stall coverage");
        watching=false;
        unsigned expected=((fid>>56)&7)?30464:16320;
        if (current.size()!=expected || old_reads!=(reading?expected:0)) fail("reference count mismatch");
        if (in_count!=WORDS || sink_count!=WORDS || !first_input || !end_input ||
                !end_sink || !first_payload || prefix_beats!=prefix) fail("monitor count");
        previous=current;
        fprintf(stderr,"PASS %llx cycles %u reordered %u tx_stalls %u reads %u writes %u rd_holds %u in_stalls %u ring_stalls %u first_input %u end_input %u end_sink %u first_offer %u first_payload %u first_output %u prefix_beats %u\n",
            (unsigned long long)fid,ticks-base,reordered,stalls,old_reads,unsigned(current.size()),read_holds,in_stalls,ring_stalls,
            first_input,end_input,end_sink,first_offer,first_payload,first_output,prefix_beats);
    }
    void save(const char *path) {
        if (result.size() != RESULT || result[RESULT-4] != 0x37525043 ||
            result[RESULT-2] || result[RESULT-1])
            fail("envelope trailer");
        ofstream output(path, ios::binary | ios::trunc);
        for (uint32_t word : result) {
            for (unsigned byte = 0; byte < 4; ++byte)
                output.put(static_cast<char>((word >> (8*byte)) & 255));
        }
        output.close();
        if (!output) fail("write envelope file");
        ofstream ref(string(path)+".last", ios::binary | ios::trunc);
        ref.write(reinterpret_cast<const char *>(current.data()),current.size()*16);
        ref.close();
        if (!ref) fail("write LAST file");
    }

};

int main(int argc, char **argv) {
    if (argc < 5 || argc%4 != 1) {
        fprintf(stderr, "usage: %s INPUT_TILED OUTPUT_ENVELOPE FID RESET\n", argv[0]);
        return 2;
    }
    Verilated::commandArgs(argc,argv);
    Verilated::threadContextp()->threads(1);
    Bench b(argv[1]);
    b.pad=64;
    b.prefix=61440;
    b.d.rst_n = 0;
    b.d.credit_reset_n = 0;
    for (int i = 0; i < 8; i++) b.step();
    b.d.rst_n = 1;
    b.d.credit_reset_n = 1;
    b.d.credit_init = 1;
    b.step();
    b.d.credit_init = 0;
    for (int i = 0; i < 10; i++) b.step();
    for (int i=1; i<argc; i+=4) {
        if(i>1) b.input=read_frame(argv[i]);
        b.run(i==1,atoi(argv[i+3])!=0,strtoull(argv[i+2],nullptr,0));
        b.save(argv[i+1]);
    }
    b.d.final();
    return 0;
}
