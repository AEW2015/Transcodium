#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { Width = 3840, Height = 2160, OutW = Width / 2, OutH = Height / 2,
       InY = Width * Height, OutY = OutW * OutH };

static unsigned clamp_index(int index, unsigned limit)
{
    if (index < 0) return 0;
    return (unsigned)index < limit ? (unsigned)index : limit - 1;
}

static uint8_t q8(unsigned a, unsigned b, unsigned c, unsigned d,
                  unsigned e, unsigned f, unsigned g, unsigned h)
{
    int sum = -2 * (int)(a + h) - 11 * (int)(b + g) + 30 * (int)(c + f) + 111 * (int)(d + e);
    int rounded = sum + 128;
    if (rounded <= 0) return 0;
    if (rounded >= 255 * 256) return 255;
    return (uint8_t)(rounded >> 8);
}

static uint8_t horizontal_edge(const uint8_t *row, int x)
{
    uint8_t sample[8];
    for (int t = 0; t < 8; ++t) sample[t] = row[clamp_index(2 * x - 3 + t, Width)];
    return q8(sample[0], sample[1], sample[2], sample[3], sample[4], sample[5], sample[6], sample[7]);
}

static void filter(const uint8_t *source, uint8_t *horizontal, uint8_t *output)
{
    for (int y = 0; y < Height; ++y) {
        const uint8_t *row = source + y * Width;
        uint8_t *passed = horizontal + y * OutW;
        passed[0] = horizontal_edge(row, 0);
        passed[1] = horizontal_edge(row, 1);
        for (int x = 2; x < OutW - 2; ++x) {
            const uint8_t *p = row + 2 * x - 3;
            passed[x] = q8(p[0], p[1], p[2], p[3], p[4], p[5], p[6], p[7]);
        }
        passed[OutW - 2] = horizontal_edge(row, OutW - 2);
        passed[OutW - 1] = horizontal_edge(row, OutW - 1);
    }
    for (int y = 0; y < OutH; ++y) {
        const uint8_t *rows[8];
        for (int t = 0; t < 8; ++t) rows[t] = horizontal + clamp_index(2 * y - 3 + t, Height) * OutW;
        uint8_t *out = output + y * OutW;
        for (int x = 0; x < OutW; ++x) {
            out[x] = q8(rows[0][x], rows[1][x], rows[2][x], rows[3][x],
                         rows[4][x], rows[5][x], rows[6][x], rows[7][x]);
        }
    }
}

static uint8_t box(const uint8_t *p, unsigned stride)
{
    return (uint8_t)((p[0] + p[1] + p[stride] + p[stride + 1] + 2) >> 2);
}

static int matches_box(const uint8_t *source, const uint8_t *output)
{
    for (int y = 0; y < OutH; ++y) {
        const uint8_t *in = source + 2 * y * Width;
        for (int x = 0; x < OutW; ++x) {
            if (box(in + 2 * x, Width) != output[y * OutW + x]) return 0;
        }
    }
    const uint8_t *u = source + InY;
    const uint8_t *v = u + InY / 4;
    output += OutY;
    for (int y = 0; y < OutH / 2; ++y) {
        for (int x = 0; x < OutW / 2; ++x) {
            int in = 2 * y * OutW + 2 * x;
            int out = y * OutW + 2 * x;
            if (box(u + in, OutW) != output[out] || box(v + in, OutW) != output[out + 1]) return 0;
        }
    }
    return 1;
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "Usage: %s BOX.nv12 FRAME_COUNT < UHD.i420 > FILTERED.nv12\n", argv[0]);
        return EXIT_FAILURE;
    }
    char *end;
    errno = 0;
    unsigned long frames = strtoul(argv[2], &end, 10);
    if (errno || argv[2][0] < '0' || argv[2][0] > '9' || *end || frames == 0) {
        fprintf(stderr, "FRAME_COUNT must be a positive decimal integer\n");
        return EXIT_FAILURE;
    }
    FILE *baseline = fopen(argv[1], "rb");
    uint8_t *input = malloc(3 * InY / 2);
    uint8_t *horizontal = malloc(OutW * Height);
    uint8_t *output = malloc(3 * OutY / 2);
    if (!baseline || !input || !horizontal || !output) {
        fprintf(stderr, "Could not open the box raster or allocate frame buffers\n");
        return EXIT_FAILURE;
    }
    for (unsigned long frame = 0; frame < frames; ++frame) {
        if (fread(input, 1, 3 * InY / 2, stdin) != 3 * InY / 2 ||
            fread(output, 1, 3 * OutY / 2, baseline) != 3 * OutY / 2 ||
            !matches_box(input, output)) {
            fprintf(stderr, "Source/FPGA box mismatch or missing picture at frame %lu\n", frame);
            return EXIT_FAILURE;
        }
        filter(input, horizontal, output);
        if (fwrite(output, 1, 3 * OutY / 2, stdout) != 3 * OutY / 2) return EXIT_FAILURE;
    }
    if (fgetc(stdin) != EOF || ferror(stdin) || ferror(baseline) || fflush(stdout)) return EXIT_FAILURE;
    fprintf(stderr, "Matched every baseline luma and chroma sample for %lu frames\n", frames);
    fclose(baseline);
    free(input);
    free(horizontal);
    free(output);
    return EXIT_SUCCESS;
}
