// SPDX-License-Identifier: 0BSD
// Measure the luma representation with floating-point DCT and inverse DCT.
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum {
    WIDTH = 1920,
    HEIGHT = 1080,
    LUMA = WIDTH * HEIGHT,
    FRAME_BYTES = LUMA * 3 / 2,
    MAX_BLOCK = 32,
};

static void project_block(const uint8_t *input, uint8_t *output, int x, int y, int block, int keep,
                          double basis[MAX_BLOCK][MAX_BLOCK])
{
    double horizontal[MAX_BLOCK][MAX_BLOCK] = {{0}};
    double coefficients[MAX_BLOCK][MAX_BLOCK] = {{0}};
    double vertical_inverse[MAX_BLOCK][MAX_BLOCK] = {{0}};
    const int rows = y + block <= HEIGHT ? block : HEIGHT - y;

    for (int row = 0; row < block; ++row) {
        const int source_y = row < rows ? y + row : HEIGHT - 1;
        for (int fx = 0; fx < keep; ++fx)
            for (int col = 0; col < block; ++col)
                horizontal[row][fx] += input[source_y * WIDTH + x + col] * basis[fx][col];
    }
    for (int fy = 0; fy < keep; ++fy)
        for (int fx = 0; fx < keep; ++fx)
            for (int row = 0; row < block; ++row)
                coefficients[fy][fx] += horizontal[row][fx] * basis[fy][row];

    for (int row = 0; row < rows; ++row)
        for (int fx = 0; fx < keep; ++fx)
            for (int fy = 0; fy < keep; ++fy)
                vertical_inverse[row][fx] += coefficients[fy][fx] * basis[fy][row];

    for (int row = 0; row < rows; ++row)
        for (int col = 0; col < block; ++col) {
            double result = 0;
            for (int fx = 0; fx < keep; ++fx)
                result += vertical_inverse[row][fx] * basis[fx][col];
            const long value = lround(result);
            output[(y + row) * WIDTH + x + col] = value < 0 ? 0 : value > 255 ? 255 : value;
        }
}

int main(int argc, char **argv)
{
    if (argc != 5) {
        fprintf(stderr, "usage: %s INPUT.yuv OUTPUT.yuv BLOCK KEEP\n", argv[0]);
        return 2;
    }
    const int block = atoi(argv[3]), keep = atoi(argv[4]);
    if ((block != 16 && block != 32) || keep < 1 || keep > block)
        return 2;
    FILE *input = fopen(argv[1], "rb"), *output = fopen(argv[2], "wb");
    uint8_t *source = malloc(FRAME_BYTES), *distorted = malloc(LUMA);
    if (!input || !output || !source || !distorted)
        return 2;
    double basis[MAX_BLOCK][MAX_BLOCK];
    const double pi = acos(-1.0);
    for (int k = 0; k < keep; ++k)
        for (int x = 0; x < block; ++x)
            basis[k][x] = sqrt((k == 0 ? 1.0 : 2.0) / block) * cos(pi * k * (x + 0.5) / block);

    int frames = 0;
    size_t bytes;
    while ((bytes = fread(source, 1, FRAME_BYTES, input)) == FRAME_BYTES) {
        for (int y = 0; y < HEIGHT; y += block)
            for (int x = 0; x < WIDTH; x += block)
                project_block(source, distorted, x, y, block, keep, basis);
        if (fwrite(distorted, 1, LUMA, output) != LUMA ||
            fwrite(source + LUMA, 1, FRAME_BYTES - LUMA, output) != FRAME_BYTES - LUMA)
            return 2;
        ++frames;
    }
    const int read_failed = bytes != 0 || ferror(input);
    const int write_failed = fclose(output);
    fclose(input);
    free(source);
    free(distorted);
    printf("%d frames, %d coefficients/frame\n", frames,
           WIDTH / block * ((HEIGHT + block - 1) / block) * keep * keep);
    return frames && !read_failed && !write_failed ? 0 : 2;
}
