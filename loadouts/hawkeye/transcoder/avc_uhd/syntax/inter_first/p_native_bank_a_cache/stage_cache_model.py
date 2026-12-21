"""Specialize the sealed Bank A scheduler for retained native reference beats."""


def stage(text):
    def replace(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f"sealed model has an unexpected source boundary at {old!r}")
        text = text.replace(old, new)

    replace("#include <algorithm>", '#include "reference_cache.hpp"\n\n#include <algorithm>')
    replace("const auto& returned) {", "const auto& returned, unsigned credits = reference_credits) {")
    replace("if (request >= reference_credits) first = std::max(first, returned(request - reference_credits) + 1);",
            "if (request >= credits) first = std::max(first, returned(request - credits) + 1);")
    replace("    Cycle shift = 0, opened = 0,", "    int64_t shift = 0;\n    Cycle opened = 0,")
    replace("    bool open = false;", """    bool open = false;
    unsigned credits = reference_credits, local_hits = 0;
    ReferenceCache cache;
    std::array<bool, maximum_window_beats> local{};
    std::array<ReferenceBeat, maximum_window_beats> snapshots{};

    explicit Decoder(const Trace& source) : trace(source) {}

    void configure(unsigned capacity, unsigned outstanding, const std::vector<uint8_t>& surface) {
        cache.attach(capacity, surface);
        credits = outstanding;
    }""")
    replace('check(ready >= next.last + shift, "shared memory sped up a fixed native interval");\n                shift = ready - next.last;',
            'check(ready >= opened, "reference window retired before it opened");\n                shift = int64_t(ready) - next.last;')
    replace("issued - returned >= reference_credits", "issued - returned >= credits")
    replace("return return_time[i]; });", "return return_time[i]; }, credits);")
    replace("return open && returned < issued &&", "return open && returned < issued && !local[returned] &&")
    replace("    void grant(Cycle now) { grant_time[issued++] = now; ++read_beats; }\n    void retire(Cycle now) { return_time[returned++] = now; }", """    bool has_local_return(Cycle now) const {
        return open && returned < issued && local[returned] && now > grant_time[returned];
    }

    bool admit_hit(Cycle now) {
        if (!wants(now)) return false;
        const auto* hit = cache.lookup(recorded(issued).offset);
        if (!hit) return false;
        snapshots[issued] = *hit;
        local[issued] = true;
        grant_time[issued++] = now;
        ++local_hits;
        return true;
    }

    void grant(Cycle now) {
        local[issued] = false;
        grant_time[issued++] = now;
        ++read_beats;
    }

    void retire(Cycle now) {
        const auto offset = recorded(returned).offset;
        if (local[returned]) {
            check(cache.exact(offset, snapshots[returned]), "cached bytes differed from the original reference beat");
        } else {
            cache.fill(offset);
        }
        return_time[returned++] = now;
    }""")
    replace("bool isolated = false, write = false, scale = false, fenced = false, scaled_store = false, throttle = false;",
            """bool isolated = false, write = false, scale = false, fenced = false, scaled_store = false, throttle = false;
    unsigned cache_lines = 0, credits = reference_credits;""")
    replace("void run(const std::array<Trace, lanes>& traces, const Scenario& config) {",
            "void run(const std::array<Trace, lanes>& traces, const Scenario& config, const std::vector<uint8_t>& reference) {")
    replace("""    std::array<Decoder, lanes> decoders{{{traces[0]}, {traces[1]}, {traces[2]}, {traces[3]},
                                        {traces[4]}, {traces[5]}, {traces[6]}, {traces[7]}}};""",
            """    std::array<Decoder, lanes> decoders{
        Decoder(traces[0]), Decoder(traces[1]), Decoder(traces[2]), Decoder(traces[3]),
        Decoder(traces[4]), Decoder(traces[5]), Decoder(traces[6]), Decoder(traces[7])};
    for (auto& decoder : decoders) decoder.configure(config.cache_lines, config.credits, reference);""")
    replace("payload_conflicts = 0, reads = 0;", "payload_conflicts = 0, reads = 0, hits = 0;")
    replace("        unsigned returning = read_clients, command = clients;",
            """        std::array<bool, lanes> retired_locally{};
        if (config.cache_lines) {
            for (unsigned i = 0; i < lanes; ++i) {
                auto& decoder = decoders[i];
                if (decoder.has_local_return(now)) {
                    decoder.retire(now);
                    retired_locally[i] = true;
                }
                decoder.admit_hit(now);
            }
        }
        unsigned returning = read_clients, command = clients;""")
    replace("client < lanes ? decoders[client].has_return(now) : config.scale && scaler.has_return(now)",
            "client < lanes ? !retired_locally[client] && decoders[client].has_return(now) : config.scale && scaler.has_return(now)")
    replace("        reads += lane.read_beats;", "        reads += lane.read_beats;\n        hits += lane.local_hits;")
    replace("check(reads == native_reference_beats", "check(reads + hits == native_reference_beats")
    replace("    std::cout << '\\n';", "    std::cout << ' ' << hits << '\\n';")
    replace('check(argc == 10, "expected one capture and eight measured source VCL durations");',
            'check(argc == 11, "expected the trace, AU0 I420 surface and eight measured VCL durations");')
    replace("std::stoul(argv[i + 2])", "std::stoul(argv[i + 3])")
    replace("""    for (const auto& config : {Scenario{"isolated", true}, {"decode_shared"}, {"shared_writer", false, true},
                               {"overlap_scaler", false, true, true}, {"overlap_scaled_store", false, true, true, false, true},
                               {"overlap_throttled", false, true, true, false, true, true},
                               {"fenced_then_scaler", false, true, true, true}})
        run(traces, config);""",
            """    std::vector<uint8_t> reference(picture_beats * 32);
    std::ifstream surface(argv[2], std::ios::binary);
    check(bool(surface.read(reinterpret_cast<char*>(reference.data()), reference.size())) &&
          surface.peek() == std::ifstream::traits_type::eof(), "expected exactly one native AU0 I420 surface");
    for (const auto& config : {Scenario{"isolated", true},
                              {"control", false, true, true, false, true, true},
                              {"credits8", false, true, true, false, true, true, 0, 8},
                              {"cache32", false, true, true, false, true, true, 32},
                              {"cache64", false, true, true, false, true, true, 64},
                              {"cache128", false, true, true, false, true, true, 128},
                              {"cache256", false, true, true, false, true, true, 256},
                              {"cache512", false, true, true, false, true, true, 512},
                              {"cache256_credits8", false, true, true, false, true, true, 256, 8}})
        run(traces, config, reference);""")
    return text
