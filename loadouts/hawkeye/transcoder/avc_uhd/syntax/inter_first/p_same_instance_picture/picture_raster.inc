class PictureRaster {
    std::vector<uint8_t> pixels = std::vector<uint8_t>(12441600);
    std::vector<bool> written = std::vector<bool>(pixels.size());
    unsigned sample_count = 0;

public:
    void write(unsigned address, unsigned index, uint8_t value) {
        check(address < 32400 && index < 384, "reconstructed sample outside the UHD raster");
        const auto [plane, x, y] = position(index);
        const unsigned size = plane == 0 ? 16 : 8;
        const unsigned px = (address % 240) * size + x;
        const unsigned py = (address / 240) * size + y;
        const unsigned target = offset[plane] + py * width[plane] + px;
        check(!written[target], "reconstructed sample was written twice");
        written[target] = true;
        pixels[target] = value;
        ++sample_count;
    }

    void write_intra(unsigned address, unsigned chunk, unsigned index, uint8_t value) {
        if (chunk < 4) {
            const unsigned x = 8 * (chunk % 2) + index % 8;
            const unsigned y = 8 * (chunk / 2) + index / 8;
            write(address, 16 * y + x, value);
        } else {
            write(address, 64 * chunk + index, value);
        }
    }

    void finish(const char* path) const {
        check(sample_count == pixels.size(), "incomplete full-picture I420 reconstruction");
        std::ofstream file(path, std::ios::binary);
        check(bool(file), "could not create full-picture I420 output");
        file.write(reinterpret_cast<const char*>(pixels.data()), pixels.size());
        file.close();
        check(bool(file), "could not write full-picture I420 output");
    }
};
