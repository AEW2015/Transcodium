// Reuse the stand-alone fixed-point host filter on independently decoded camera samples.
#define main scale_luma_q8_file_driver
#include "scale_luma_q8.c"
#undef main

static unsigned le_sample(const uint8_t *picture, unsigned index)
{
    return (unsigned)picture[2 * index + 1] << 8 | picture[2 * index];
}

static uint8_t legal(unsigned sample, unsigned maximum)
{
    return sample < 16 ? 16 : sample > maximum ? maximum : sample;
}

int main(int argc, char **argv)
{
    if (argc != 3) return EXIT_FAILURE;
    FILE *stock = fopen(argv[1], "rb");
    FILE *expected = fopen(argv[2], "wb");
    uint8_t *decoded = malloc(4 * InY);
    uint8_t *normalized = malloc(3 * InY / 2);
    uint8_t *scratch = malloc(OutW * Height);
    uint8_t *box_nv12 = malloc(3 * OutY / 2);
    uint8_t *q8_luma = malloc(OutY);
    if (!stock || !expected || !decoded || !normalized || !scratch || !box_nv12 || !q8_luma ||
        fread(decoded, 1, 4 * InY, stock) != 4 * InY || fgetc(stock) != EOF || ferror(stock))
        return EXIT_FAILURE;

    for (unsigned i = 0; i < InY; ++i) normalized[i] = legal((le_sample(decoded, i) + 2) >> 2, 235);
    for (unsigned plane = 0; plane < 2; ++plane) {
        const unsigned base = InY + plane * InY / 2;
        for (unsigned y = 0; y < OutH; ++y)
            for (unsigned x = 0; x < OutW; ++x) {
                const unsigned at = base + y * 2 * OutW + x;
                normalized[InY + plane * InY / 4 + y * OutW + x] =
                    legal((le_sample(decoded, at) + le_sample(decoded, at + OutW) + 4) >> 3, 240);
            }
    }

    for (unsigned y = 0; y < OutH; ++y)
        for (unsigned x = 0; x < OutW; ++x)
            box_nv12[y * OutW + x] = box(normalized + 2 * y * Width + 2 * x, Width);
    for (unsigned plane = 0; plane < 2; ++plane)
        for (unsigned y = 0; y < OutH / 2; ++y)
            for (unsigned x = 0; x < OutW / 2; ++x)
                box_nv12[OutY + y * OutW + 2 * x + plane] =
                    box(normalized + InY + plane * InY / 4 + 2 * y * OutW + 2 * x, OutW);

    filter(normalized, scratch, q8_luma);
    const int result = fwrite(normalized, 1, InY, expected) == InY &&
                       fwrite(box_nv12, 1, 3 * OutY / 2, expected) == 3 * OutY / 2 &&
                       fwrite(q8_luma, 1, OutY, expected) == OutY && fflush(expected) == 0;
    fclose(stock);
    fclose(expected);
    free(decoded);
    free(normalized);
    free(scratch);
    free(box_nv12);
    free(q8_luma);
    return result ? EXIT_SUCCESS : EXIT_FAILURE;
}
