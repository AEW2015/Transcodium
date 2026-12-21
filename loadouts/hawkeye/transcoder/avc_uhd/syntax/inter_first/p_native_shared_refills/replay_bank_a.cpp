#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Cycle = uint32_t;
constexpr unsigned lanes = 8, reference_credits = 4, maximum_window_beats = 12;
constexpr unsigned band_beats = 2880, picture_beats = 388800, scale_bursts = 48600;
constexpr unsigned native_reference_beats = 1708745;

void check(bool valid, const char* problem) {
    if (!valid) throw std::runtime_error(problem);
}

struct Request {
    Cycle accept, offer, response;
    unsigned offset;
};

struct Event {
    Cycle first, last;
    unsigned index;
    unsigned entries;
    unsigned span;
    bool window;
};

struct Trace {
    Cycle duration = 0;
    unsigned first_mb = 0;
    std::vector<Event> events;
    std::vector<Request> requests;
};

Cycle minimum_offer(Cycle start, unsigned request, const auto& accepted, const auto& returned) {
    Cycle first = start + 1;
    if (request) first = std::max(first, accepted(request - 1) + 1);
    if (request >= reference_credits) first = std::max(first, returned(request - reference_credits) + 1);
    return first;
}

std::array<Trace, lanes> load(const char* path, const std::array<Cycle, lanes>& durations) {
    std::ifstream input(path);
    check(bool(input), "could not read the native Bank A capture");
    std::array<Trace, lanes> traces;
    unsigned slices = 0, groups = 0, all_requests = 0, all_chunks = 0, next_mb = 0, next_chunk = 0;
    Cycle origin = 0;
    Trace* trace = nullptr;
    Event window{};
    bool open_window = false;
    for (char tag; input >> tag;) {
        Cycle captured;
        check(bool(input >> captured), "truncated trace event");
        if (tag == 'S') {
            check(!open_window && slices < lanes && next_chunk == 0, "invalid VCL boundary in captured port events");
            if (trace) origin += trace->duration;
            trace = &traces[slices];
            trace->duration = durations[slices++];
            check(bool(input >> trace->first_mb) && trace->first_mb == next_mb && captured >= origin &&
                  captured < origin + trace->duration, "slice trace start disagrees with the verified raster");
            continue;
        }
        check(trace && captured >= origin && captured - origin < trace->duration, "event escaped its measured VCL interval");
        const Cycle cycle = captured - origin;
        if (tag == 'W') {
            check(!open_window, "overlapping native refill windows");
            open_window = true;
            window = Event{cycle, 0, unsigned(trace->requests.size()), 0, 0, true};
            groups = 0;
        } else if (tag == 'Q') {
            Cycle offer;
            unsigned plane, x, y;
            check(bool(input >> offer >> plane >> x >> y), "invalid captured read command");
            check(open_window && plane < 3 && offer >= origin && offer <= captured && x % 32 == 0 &&
                  x < (plane ? 1920u : 3840u) && y < (plane ? 1080u : 2160u), "request escaped the aligned AU0 planes");
            check(trace->requests.size() - window.index < maximum_window_beats, "refill window exceeds geometry");
            constexpr unsigned y_bytes = 3840 * 2160, c_bytes = 1920 * 1080;
            const unsigned offset = (plane ? y_bytes + (plane - 1) * c_bytes : 0) + y * (plane ? 1920 : 3840) + x;
            trace->requests.push_back({cycle, offer - origin, 0, offset});
            ++all_requests;
        } else if (tag == 'R') {
            check(open_window && window.index + groups < trace->requests.size(), "response has no offered beat");
            auto& request = trace->requests[window.index + groups++];
            check(cycle > request.accept, "memory response preceded its read command");
            request.response = cycle;
        } else if (tag == 'E') {
            check(open_window && groups > 0 && window.index + groups == trace->requests.size(), "window retired with live reads");
            window.last = cycle;
            window.entries = groups;
            for (unsigned i = 0; i < groups; ++i) {
                auto request = [&](unsigned idx) -> const Request& { return trace->requests[window.index + idx]; };
                const auto& recorded = request(i);
                const auto earliest = minimum_offer(window.first, i, [&](unsigned idx) { return request(idx).accept; },
                                                    [&](unsigned idx) { return request(idx).response; });
                check(recorded.offer >= earliest && recorded.response < window.last, "captured read violated window or credit ordering");
            }
            open_window = false;
            trace->events.push_back(window);
        } else if (tag == 'C') {
            unsigned address, index, span;
            check(bool(input >> address >> index >> span) && !open_window && address == next_mb && index == next_chunk &&
                  (span == 1 || (span == 4 && (index == 4 || index == 8))) && index + span <= 12,
                  "capture lost reconstructed raster chunk order");
            trace->events.push_back({cycle, cycle, address, index, span, false});
            all_chunks += span;
            next_chunk += span;
            if (next_chunk == 12) { next_chunk = 0; ++next_mb; }
        } else {
            throw std::runtime_error("unknown native port event");
        }
        if (!open_window && trace->events.size() > 1) {
            const auto size = trace->events.size();
            check(trace->events[size - 2].last <= trace->events.back().first, "native event segments overlap");
        }
    }
    check(input.eof() && slices == lanes && !open_window && next_mb == 32400 && !next_chunk &&
          all_requests == native_reference_beats && all_chunks == 32400 * 12, "incomplete native Bank A source capture");
    return traces;
}

struct BandWriter {
    struct Band { Cycle ready; unsigned owner, remaining; };
    struct WriteAck { Cycle due; unsigned owner; };
    std::array<bool, lanes> pending_band{};
    std::deque<Band> bands;
    std::deque<WriteAck> outstanding;
    unsigned bursts = 0, acks = 0, peak = 0;
    Cycle fence = 0;

    void queue(Cycle ready, unsigned owner) {
        check(!pending_band[owner], "decoder overran its reserved band buffer");
        pending_band[owner] = true;
        bands.push_back({ready, owner, band_beats});
    }

    bool wants(Cycle now) const {
        return !bands.empty() && bands.front().ready <= now && outstanding.size() < 8;
    }

    void grant(Cycle now) {
        auto& band = bands.front();
        const bool last = --band.remaining == 0;
        outstanding.push_back({now + 9, last ? band.owner : lanes});
        peak = std::max(peak, unsigned(outstanding.size()));
        ++bursts;
        if (last) bands.pop_front();
    }

    void advance(Cycle now) {
        if (outstanding.empty() || outstanding.front().due > now) return;
        if (outstanding.front().owner < lanes) pending_band[outstanding.front().owner] = false;
        outstanding.pop_front();
        if (++acks == picture_beats) fence = now;
    }
};

struct Decoder {
    const Trace& trace;
    unsigned index = 0, issued = 0, returned = 0, read_beats = 0;
    Cycle shift = 0, opened = 0, intake_ready = 0, finish = 0, writer_stalls = 0;
    bool open = false;
    std::array<Cycle, maximum_window_beats> grant_time{}, return_time{};

    const Event& event() const { return trace.events[index]; }
    const Request& recorded(unsigned i) const { return trace.requests[event().index + i]; }

    void advance(Cycle now, BandWriter* writer, unsigned owner) {
        if (finish) return;
        while (index < trace.events.size()) {
            const auto& next = event();
            const Cycle nominal = next.first + shift;
            if (open) {
                if (returned != next.entries) return;
                const auto last = next.entries - 1;
                const Cycle ready = return_time[last] + next.last - recorded(last).response;
                if (ready > now) return;
                check(ready >= next.last + shift, "shared memory sped up a fixed native interval");
                shift = ready - next.last;
                open = false;
                ++index;
            } else if (now < nominal) {
                return;
            } else if (next.window) {
                opened = nominal;
                issued = returned = 0;
                open = true;
                return;
            } else {
                if (writer) {
                    if (now < intake_ready) return;
                    const bool completes_band = next.index % 240 == 239 && next.entries + next.span == 12;
                    if (completes_band && writer->pending_band[owner]) return;
                    intake_ready = now + next.span * (next.entries < 4 ? 9 : 5);
                    writer_stalls += now - nominal;
                    shift += now - nominal;
                    if (completes_band) writer->queue(intake_ready, owner);
                } else {
                    check(now == nominal, "standalone replay lost a captured reconstruction cycle");
                }
                ++index;
            }
        }
        if (now >= trace.duration + shift) finish = now;
    }

    bool wants(Cycle now) const {
        if (!open || issued >= event().entries || issued - returned >= reference_credits) return false;
        const auto baseline = minimum_offer(event().first, issued, [&](unsigned i) { return recorded(i).accept; },
                                            [&](unsigned i) { return recorded(i).response; });
        const auto current = minimum_offer(opened, issued, [&](unsigned i) { return grant_time[i]; },
                                           [&](unsigned i) { return return_time[i]; });
        return now >= current + recorded(issued).accept - baseline;
    }

    bool has_return(Cycle now) const {
        return open && returned < issued &&
               now >= grant_time[returned] + recorded(returned).response - recorded(returned).accept;
    }

    void grant(Cycle now) { grant_time[issued++] = now; ++read_beats; }
    void retire(Cycle now) { return_time[returned++] = now; }
};

struct Scaler {
    std::deque<Cycle> returns;
    std::deque<Cycle> output_acks;
    unsigned bursts = 0, beats = 0, written = 0, retired = 0;
    unsigned in_burst = 0;
    Cycle next_request = 0, done = 0, write_fence = 0;

    bool wants(Cycle now, bool allowed) const {
        return allowed && now >= next_request && returns.size() < 4 && bursts < scale_bursts;
    }

    void grant(Cycle now) {
        returns.push_back(now + 9 + bursts % 5);
        next_request = now + 44;
        ++bursts;
    }

    bool has_return(Cycle now) const { return !returns.empty() && now >= returns.front(); }

    void retire(Cycle now) {
        if (++in_burst == 8) { returns.pop_front(); in_burst = 0; }
        if (++beats == picture_beats) done = now;
    }

    bool wants_write() const { return written < beats / 4 && output_acks.size() < 8; }
    void output(Cycle now) { ++written; output_acks.push_back(now + 9); }
    void advance(Cycle now) {
        if (output_acks.empty() || output_acks.front() > now) return;
        output_acks.pop_front();
        if (++retired == picture_beats / 4) write_fence = now;
    }
};

struct Scenario {
    const char* name;
    bool isolated = false, write = false, scale = false, fenced = false, scaled_store = false, throttle = false;
};

void run(const std::array<Trace, lanes>& traces, const Scenario& config) {
    std::array<Decoder, lanes> decoders{{{traces[0]}, {traces[1]}, {traces[2]}, {traces[3]},
                                        {traces[4]}, {traces[5]}, {traces[6]}, {traces[7]}}};
    BandWriter writer;
    Scaler scaler;
    constexpr unsigned read_clients = lanes + 1, clients = read_clients + 2;
    constexpr unsigned scaler_id = lanes, writer_id = lanes + 1, output_id = lanes + 2;
    unsigned grant_cursor = 0, return_cursor = 0, payload_conflicts = 0, reads = 0;
    Cycle complete = 0;
    bool prefer_write = false;
    for (Cycle now = 0; !complete; ++now) {
        check(now < 25000000, "shared Bank A replay did not finish");
        writer.advance(now);
        scaler.advance(now);
        for (unsigned i = 0; i < lanes; ++i) decoders[i].advance(now, config.write ? &writer : nullptr, i);
        const auto decode_done = std::all_of(decoders.begin(), decoders.end(), [](const Decoder& d) { return d.finish != 0; });
        if (decode_done && (!config.write || writer.fence) && (!config.scale || scaler.done) &&
            (!config.scaled_store || scaler.write_fence)) {
            complete = now;
            break;
        }
        if (config.isolated) {
            for (auto& decoder : decoders) {
                if (decoder.has_return(now)) decoder.retire(now);
                if (decoder.wants(now)) decoder.grant(now);
            }
            continue;
        }
        unsigned returning = read_clients, command = clients;
        for (unsigned i = 0; i < read_clients; ++i) {
            const auto client = (return_cursor + i) % read_clients;
            if (client < lanes ? decoders[client].has_return(now) : config.scale && scaler.has_return(now)) {
                returning = client;
                break;
            }
        }
        auto next_command = [&](bool allow_writes) {
            for (unsigned i = 0; i < clients; ++i) {
                const auto client = (grant_cursor + i) % clients;
                if (client < lanes && decoders[client].wants(now)) return client;
                if (client == scaler_id && config.scale && scaler.wants(now, !config.fenced || writer.fence)) return client;
                if (allow_writes && client == writer_id && config.write && writer.wants(now)) return client;
                if (allow_writes && client == output_id && config.scaled_store && scaler.wants_write()) return client;
            }
            return clients;
        };
        if (!config.throttle || now % 7 >= 2) command = next_command(true);
        if (returning < read_clients && command >= writer_id && command < clients) {
            ++payload_conflicts;
            if (prefer_write) returning = read_clients;
            else command = next_command(false);
            prefer_write = !prefer_write;
        }
        if (returning < read_clients) {
            if (returning < lanes) decoders[returning].retire(now);
            else scaler.retire(now);
            return_cursor = (returning + 1) % read_clients;
        }
        if (command < clients) {
            if (command < lanes) decoders[command].grant(now);
            else if (command == scaler_id) scaler.grant(now);
            else if (command == writer_id) writer.grant(now);
            else scaler.output(now);
            grant_cursor = (command + 1) % clients;
        }
    }
    Cycle decoder_done = 0, writer_stalls = 0;
    for (const auto& lane : decoders) {
        if (config.isolated) check(lane.finish == lane.trace.duration, "isolated retiming did not reproduce exact source cycles");
        decoder_done = std::max(decoder_done, lane.finish);
        writer_stalls += lane.writer_stalls;
        reads += lane.read_beats;
    }
    check(reads == native_reference_beats && (!config.write || (writer.bursts == picture_beats && writer.acks == picture_beats)) &&
          (!config.scale || (scaler.bursts == scale_bursts && scaler.beats == picture_beats)) &&
          (!config.scaled_store || (scaler.written == picture_beats / 4 && scaler.retired == picture_beats / 4)),
          "shared replay lost payload or a completion fence");
    std::cout << config.name << ' ' << complete << ' ' << decoder_done << ' ' << writer.fence << ' ' << scaler.done << ' '
              << scaler.write_fence << ' ' << reads << ' ' << writer.bursts << ' ' << scaler.bursts << ' '
              << scaler.beats << ' ' << scaler.written << ' ' << writer_stalls << ' ' << payload_conflicts << ' ' << writer.peak;
    for (const auto& lane : decoders) std::cout << ' ' << lane.finish;
    std::cout << '\n';
}
}

int main(int argc, char** argv) try {
    check(argc == 10, "expected one capture and eight measured source VCL durations");
    std::array<Cycle, lanes> durations;
    for (unsigned i = 0; i < lanes; ++i) durations[i] = std::stoul(argv[i + 2]);
    const auto traces = load(argv[1], durations);
    for (const auto& config : {Scenario{"isolated", true}, {"decode_shared"}, {"shared_writer", false, true},
                               {"overlap_scaler", false, true, true}, {"overlap_scaled_store", false, true, true, false, true},
                               {"overlap_throttled", false, true, true, false, true, true},
                               {"fenced_then_scaler", false, true, true, true}})
        run(traces, config);
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
