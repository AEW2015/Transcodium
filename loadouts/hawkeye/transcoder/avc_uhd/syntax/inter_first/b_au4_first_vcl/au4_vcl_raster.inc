// Assemble only the sixteen complete macroblock rows owned by original AU4 VCL1.
class VclRaster {
    static constexpr unsigned width_y = 3840, width_c = 1920, rows_y = 256, rows_c = 128;
    static constexpr unsigned luma_bytes = width_y * rows_y, chroma_bytes = width_c * rows_c;
    static constexpr unsigned total = luma_bytes + 2 * chroma_bytes;
    std::vector<uint8_t> pixels = std::vector<uint8_t>(total);
    std::vector<bool> covered = std::vector<bool>(total);
    unsigned count = 0;

public:
    void put(unsigned address, unsigned plane, unsigned local_x, unsigned local_y, uint8_t value) {
        const unsigned size = plane ? 8 : 16;
        const unsigned stride = plane ? width_c : width_y;
        const unsigned base = plane ? luma_bytes + (plane - 1) * chroma_bytes : 0;
        const unsigned row = (address / 240) * size + local_y;
        const unsigned col = (address % 240) * size + local_x;
        const auto index = base + row * stride + col;
        check(plane < 3 && row < (plane ? rows_c : rows_y) && col < stride && index < pixels.size(),
              "accepted reconstruction escaped the native VCL raster");
        check(!covered[index], "native VCL repeated an accepted reconstruction sample");
        covered[index] = true;
        pixels[index] = value;
        ++count;
    }

    void save(const char* file) const {
        check(count == pixels.size(), "native VCL raster has missing accepted samples");
        std::ofstream output(file, std::ios::binary);
        output.write(reinterpret_cast<const char*>(pixels.data()), pixels.size());
        check(bool(output), "could not save the accepted native VCL raster");
    }
};
