"""Bind the optional window leaf at the sealed AU0 entropy and bit-accounting boundary."""

from stage_window_test import change


def entropy(text, fuse):
    text = change(text, "    logic feeder_ready, slice_complete, slice_error, source_exhausted, local_rst;",
                  """    logic feeder_ready, slice_complete, slice_error, source_exhausted, local_rst;
    logic window_fill_ready, window_wait;
    logic [8:0] window_data;
    logic [3:0] window_count, window_take;""")
    text = change(text, """    avc_cabac_bin_decoder decoder (
        .clk, .rst(local_rst), .start_valid, .start_ready, .start_done, .start_error, .bit_valid, .bit_ready, .bit_data,""",
                  f"""    // The legacy feeder may prefetch one bit per cycle. Only the window leaf retires bits.
    assign bit_ready = bit_valid && window_fill_ready;
    avc_cabac_window_reservoir #(.REFILL_BITS(1)) bit_window (
        .clk, .clear(local_rst || phase == DRAIN),
        .fill_valid(bit_valid), .fill_ready(window_fill_ready), .fill_data(bit_data), .fill_count(4'd1),
        .take_count(window_take), .window_data, .window_count
    );
    avc_cabac_bin_decoder_window #(.FUSE_COMMAND(1'b{int(fuse)})) decoder (
        .clk, .rst(local_rst), .start_valid, .start_ready, .start_done, .start_error,
        .window_data, .window_count, .take_count(window_take), .source_wait(window_wait),""")
    text = change(text, "if (bit_valid && bit_ready) bits_read <= bits_read + 1'b1;",
                  "if (window_take != 0) bits_read <= bits_read + 16'(window_take);")
    return change(text, "(source_exhausted && bit_ready)", "(source_exhausted && window_wait)")


def driver(text):
    text = change(text, 'require(delta <= 1, "CABAC bit counter reseeded or skipped a bit");',
                  'require(delta <= 9, "CABAC committed beyond the available window");')
    text = change(text, """    void save(const char* filename) const {
        require(writes == pixels.size(), "incomplete UHD surface");
        std::ofstream file(filename, std::ios::binary);
        file.write(reinterpret_cast<const char*>(pixels.data()), pixels.size());
        require(bool(file), "could not save the reconstructed UHD I420 frame");
    }""", """    void save(const char* filename, unsigned first_mb, unsigned macroblocks) const {
        const unsigned first_y = (first_mb / 240) * 16 * width;
        const unsigned strip_y = (macroblocks / 240) * 16 * width;
        constexpr unsigned full_y = width * height, full_c = full_y / 4;
        require(first_mb % 240 == 0 && macroblocks % 240 == 0 && writes == strip_y + strip_y / 2,
                "incomplete original AU0 VCL strip");
        std::ofstream file(filename, std::ios::binary);
        file.write(reinterpret_cast<const char*>(pixels.data() + first_y), strip_y);
        file.write(reinterpret_cast<const char*>(pixels.data() + full_y + first_y / 4), strip_y / 4);
        file.write(reinterpret_cast<const char*>(pixels.data() + full_y + full_c + first_y / 4), strip_y / 4);
        require(bool(file), "could not save the reconstructed VCL strip");
    }""")
    start = text.index('    require(argc == 4')
    end = text.index("    return 0;", start)
    return text[:start] + """    require(argc == 5, "expected native vectors, gap count, output strip and source first MB");
    std::ifstream input(argv[1]);
    require(bool(input), "could not open private pixel vectors");
    const unsigned gap = std::stoul(argv[2]), first = std::stoul(argv[4]);
    Replay replay;
    Source source;
    Surface surface;
    while (read(input, source) && source.first_mb != first) {}
    require(source.au == 0 && source.first_mb == first, "missing pinned original AU0 slice");
    const unsigned cycles = replay.run(source, gap, surface);
    surface.save(argv[3], first, source.macroblocks.size());
    std::cout << first << ' ' << source.macroblocks.size() << ' ' << surface.size() << ' ' << cycles << '\\n';
""" + text[end:]
