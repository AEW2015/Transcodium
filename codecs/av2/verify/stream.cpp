// Verilator model driver for 1920x1088 padded I420, little-endian planar words.
// --timed and --burst put the original camera FIFO and planar converter in RTL.
#ifdef AV2_CAMERA
#include "Vav2_camera_replay.h"
using DUT = Vav2_camera_replay;
#else
#include "Vav2_stream.h"
using DUT = Vav2_stream;
#endif
#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace fs = std::filesystem;
constexpr unsigned W = 1920, H = 1088, VISIBLE = 1080;
constexpr unsigned Y_SIZE = W*H, FRAME_SIZE = Y_SIZE*3/2, LINES = 2333;
using Picture = std::vector<uint8_t>;

// IMX477 startup30 mode. Keep the nonintegral ticks per line across frames.
uint64_t ticks(uint64_t line) {
    return line * 12000 * 1875 / 8400;
}

unsigned offset(unsigned p, unsigned x, unsigned y) {
    return p ? Y_SIZE + (p-1)*(Y_SIZE/4) + y*(W/2) + x : y*W + x;
}

struct Word {
    uint32_t data;
    uint16_t plane, x, y;
};

// Generate a scoreboard independent of the RTL. Odd luma rows produce
// a U and V word after each pair of Y words. PAD emits one plane at a time.
std::vector<Word> planar(const Picture &src) {
    std::vector<Word> words;
    words.reserve(FRAME_SIZE/4);
    auto append = [&](uint16_t p, uint16_t x, uint16_t y) {
        auto src_word = &src[offset(p,x,y)];
        uint32_t data = 0;
        for (int i = 0; i < 4; i++) data |= uint32_t(src_word[i]) << (8*i);
#ifdef AV2_CAMERA
        if (y >= (VISIBLE >> (p != 0)) && data != 0x80808080)
            throw std::runtime_error("camera replay requires neutral 8/4/4 padded rows");
#endif
        words.push_back({data,p,x,y});
    };
    for (unsigned y = 0; y < VISIBLE; ++y) {
        for (unsigned x = 0; x < W; x += 4) {
            append(0,x,y);
            if ((y & 1) && (x & 4)) {
                append(1,(x-4)/2,y/2);
                append(2,(x-4)/2,y/2);
            }
        }
    }
    for (unsigned p = 0; p < 3; ++p)
        for (unsigned y = VISIBLE >> (p != 0); y < (H >> (p != 0)); ++y)
            for (unsigned x = 0; x < (W >> (p != 0)); x += 4)
                append(p,x,y);
    return words;
}

int run(int argc, char **argv) {
    if (argc < 3) throw std::runtime_error("expected INPUT.i420 NEW_OUTDIR");
    bool burst = false, stalls = false, force_overflow = false;
#ifdef AV2_CAMERA
    bool skip_idle = false;
#endif
    int fault = -1, reset = -1, overflow = -1;
    for (int i = 3; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--burst") burst = true;
        else if (a == "--timed") continue;
#ifdef AV2_CAMERA
        else if (a == "--skip-idle") skip_idle = true;
#endif
        else if (a == "--stalls") stalls = true;
        else if ((a == "--fault" || a == "--reset" || a == "--overflow" || a == "--expect-overflow") && i+1 < argc) {
            if (a == "--overflow" || a == "--expect-overflow") {
                if (overflow >= 0) throw std::runtime_error("select one overflow case");
                force_overflow = a == "--overflow";
            }
            std::string index = argv[++i];
            if (index.find_first_not_of("0123456789") != std::string::npos)
                throw std::runtime_error("bad frame index");
            (a == "--fault" ? fault : a == "--reset" ? reset : overflow) = std::stoi(index);
        } else throw std::runtime_error("unknown option or missing argument " + a);
    }
    const uint64_t length = fs::file_size(argv[1]);
    if (!length || length % FRAME_SIZE)
        throw std::runtime_error("I420 length must be a positive multiple of 3133440");
    const int frames = int(length / FRAME_SIZE);
    if (fault >= frames || reset >= frames || overflow >= frames ||
        (fault != -1 && fault == reset) ||
        (overflow != -1 && (overflow == fault || overflow == reset)))
        throw std::runtime_error("choose distinct, in-range, zero-based fault/reset/overflow frames");
    fs::path dest = argv[2];
    if (!fs::create_directories(dest) && !fs::is_empty(dest))
        throw std::runtime_error("output directory must be empty");
    std::ifstream in(argv[1], std::ios::binary);
    in.exceptions(std::ios::badbit | std::ios::failbit);
    std::ofstream metrics(dest / "metrics.csv");
    metrics.exceptions(std::ios::badbit | std::ios::failbit);
    metrics << "frame,status,key,bytes,first_cycle,last_pixel_cycle,last_cycle,"
               "pixel_stalls,byte_stalls,fifo_peak,period_cycles\n";
    DUT d;
    auto tick = [&]() { d.clk = 1; d.eval(); };
    d.reset = 1;
    d.clk = 0;
    d.eval();
    tick();
    uint32_t rng = 0xa2b477;
    bool need_key = true;
    Picture src(FRAME_SIZE);
    for (int frame = 0; frame < frames; ++frame) {
        in.read(reinterpret_cast<char *>(src.data()), FRAME_SIZE);
        const auto words = planar(src);
        const uint64_t base_line = uint64_t(frame) * LINES, start = ticks(base_line);
        const int period = int(ticks(base_line+LINES) - start);
        size_t index = 0;
        int first = -1, last = -1, last_pixel = -1, key = -1;
        int byte_stalls = 0, pixel_stalls = 0, peak = 0;
        uint32_t previous = 0;
        bool held = false, bad = false, dropped = false;
        std::vector<uint8_t> bytes;
#ifdef AV2_CAMERA
        unsigned y = 0;
        const int limit = period;
#else
        const int limit = 4 * period;
#endif
        for (int t = 0; t < limit; ++t) {
            auto check = [&](bool ok, const char *what) {
                if (!ok) throw std::runtime_error("frame=" + std::to_string(frame) +
                    " cycle=" + std::to_string(t) + " pixel_word=" +
                    std::to_string(index) + " " + what);
            };
            rng ^= rng << 13;
            rng ^= rng >> 17;
            rng ^= rng << 5;
            d.byte_ready = !stalls || ((rng & 3) && t % 8192 >= 64);
#ifdef AV2_CAMERA
            // Keep a byte offered until the real 1024-word FIFO overflows.
            // Allow that beat and the subsequent abort to transfer afterwards.
            if (force_overflow && frame == overflow && !bad) d.byte_ready = 0;
            if (start+t >= ticks(base_line+y+1)) ++y;
            const unsigned c = unsigned(start+t-ticks(base_line+y));
            const unsigned step = burst ? 1 : 2;
            const unsigned x = 2*(c/step);
            d.word_valid = y < VISIBLE && x < W && c%step == 0;
            d.word_sof = t == 0;
            d.word_eol = d.word_valid && x == W-2;
            d.word_capture_ticks = start;
            d.word_frame_id = frame + 1;
            if (d.word_valid) {
                // Repeating the I420 chroma on both lines preserves each
                // sample exactly after the RTL vertical averaging stage.
                d.word_data = uint32_t(src[offset(0,x,y)]) |
                              uint32_t(src[offset(1,x/2,y/2)]) << 8 |
                              uint32_t(src[offset(0,x+1,y)]) << 16 |
                              uint32_t(src[offset(2,x/2,y/2)]) << 24;
            }
            const bool midway = y == VISIBLE/2 && !c;
            d.camera_fault = frame == fault && midway;
#else
            const bool midway = index == W * VISIBLE * 3 / 16;
            bad |= frame == fault && midway;
            d.pixel_valid = index < words.size() && !bad;
            if (d.pixel_valid) {
                const Word &w = words[index];
                d.pixel_x = w.x;
                d.pixel_y = w.y;
                d.pixel_plane = w.plane;
                d.pixel_data = w.data;
            }
            d.source_valid = !d.pixel_valid;
            d.source_good = !bad;
#endif
            d.reset = frame == reset && midway;
            d.clk = 0;
            d.eval();
            if (d.reset) {
                tick();
                last = t;
                dropped = true;
                break;
            }
#ifdef AV2_CAMERA
            peak = std::max(peak, int(d.fifo_count));
            check(peak <= 1024, "camera FIFO overflow");
            if (d.source_valid) {
                check(d.source_frame_id == unsigned(frame+1) && d.source_capture_ticks == start,
                      "camera metadata mismatch");
                bad |= !d.source_good;
                check(!bad || frame == fault || frame == overflow, "camera rejected picture (check FIFO)");
                if (frame == overflow)
                    check(bad && peak == 1024, "expected a full camera FIFO and failed verdict");
            }
#endif
            if (d.pixel_valid) {
                if (d.pixel_ready) {
                    check(index < words.size(), "extra pixel");
                    const Word &w = words[index++];
                    check(d.pixel_plane == w.plane && d.pixel_x == w.x &&
                          d.pixel_y == w.y && d.pixel_data == w.data, "planar input mismatch");
                    if (index == words.size()) last_pixel = t;
                } else ++pixel_stalls;
            }
            const uint32_t beat = d.byte_data | d.byte_first << 8 | d.byte_last << 9 |
                                  d.byte_abort << 10 | d.byte_key << 11;
            check(!held || (d.byte_valid && beat == previous), "stalled byte changed");
            held = d.byte_valid && !d.byte_ready;
            previous = beat;
            byte_stalls += held;
            if (d.byte_valid) {
                check(last < 0, "output after completion");
                check(bool(d.byte_first) == bytes.empty(), "bad first flag");
                check(!d.byte_abort || d.byte_last, "abort on nonterminal beat");
                if (key < 0) key = d.byte_key;
                check(key == int(d.byte_key), "key changed");
                if (d.byte_ready) {
                    if (!d.byte_abort) {
                        if (bytes.empty()) first = t;
                        bytes.push_back(d.byte_data);
                    }
                    if (d.byte_last) {
                        check(d.source_ready && d.source_valid, "missing terminal verdict");
                        dropped = d.byte_abort;
                        check(dropped == (frame == fault || frame == overflow) && dropped == bad, "bad abort verdict");
                        check(dropped || index == words.size(), "early completion");
                        check(dropped || !need_key || key, "key required after lost reference");
                        last = t;
                    }
                }
            }
            check(!(d.source_valid && d.source_ready) || last == t, "early source retirement");
            tick();
#ifdef AV2_CAMERA
            // Optional acceleration only after retirement and a quiet guard.
            // Maintain true line timestamps at the next SOF. Fault cases and
            // the default timing test still run through the entire blanking.
            if (skip_idle && fault < 0 && reset < 0 && overflow < 0 &&
                last >= 0 && t >= last+64 && y >= VISIBLE && !d.fifo_count &&
                !d.byte_valid && !d.pixel_valid && !d.source_valid) break;
#else
            if (last >= 0) break;
#endif
        }
        if (last < 0)
            throw std::runtime_error("frame " + std::to_string(frame) + " missed deadline");
        if (!dropped) {
            std::ostringstream name;
            name << std::setfill('0') << std::setw(4) << frame << ".tile";
            std::ofstream tile(dest / name.str(), std::ios::binary);
            tile.exceptions(std::ios::badbit | std::ios::failbit);
            tile.write(reinterpret_cast<const char *>(bytes.data()), bytes.size());
            tile.close();
        }
        need_key = dropped;
        const char *status = frame == reset ? "reset" : frame == overflow ? "overflow" : dropped ? "abort" : "ok";
        metrics << frame << ',' << status << ',' << key << ',' << (dropped ? 0 : bytes.size())
                << ',' << first << ',' << last_pixel << ',' << last << ',' << pixel_stalls
                << ',' << byte_stalls << ',' << peak << ',' << period << std::endl;
        std::cout << "frame=" << frame << " status=" << status << " key=" << key
                  << " bytes=" << (dropped ? 0 : bytes.size()) << " first=" << first
                  << " last_pixel=" << last_pixel << " last=" << last
                  << " pixel_stalls=" << pixel_stalls << " byte_stalls=" << byte_stalls
                  << " fifo_peak=" << peak << std::endl;
    }
    d.final();
    return 0;
}

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    try {
        return run(argc, argv);
    } catch (const std::exception &exc) {
        std::cerr << "AV2_STREAM_FAIL " << exc.what() << std::endl;
        return 1;
    }
}
