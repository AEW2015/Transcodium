// SPDX-License-Identifier: 0BSD
// LibAOM 3.8.2 scalar transforms used by the AV1 model.
#include <stdint.h>
extern void av1_inv_txfm2d_add_16x16_c(const int32_t *, uint16_t *, int, uint8_t, int);
extern void av1_inv_txfm2d_add_32x32_c(const int32_t *, uint16_t *, int, uint8_t, int);
extern int16_t av1_dc_quant_QTX(int, int, int);
extern int16_t av1_ac_quant_QTX(int, int, int);
extern void av1_rtcd(void);
extern void aom_dsp_rtcd(void);
extern void aom_scale_rtcd(void);

void init_av1(void)
{
    av1_rtcd();
    aom_dsp_rtcd();
    aom_scale_rtcd();
}

void reconstruct_luma(const int32_t *coeff, int prediction, uint8_t *pixels)
{
    uint16_t block[1024];
    for (int i = 0; i < 1024; ++i)
        block[i] = (uint16_t)prediction;
    av1_inv_txfm2d_add_32x32_c(coeff, block, 32, 0, 8);
    for (int i = 0; i < 1024; ++i)
        pixels[i] = (uint8_t)block[i];
}

void reconstruct_chroma(const int32_t *coeff, int prediction, uint8_t *pixels)
{
    uint16_t block[256];
    for (int i = 0; i < 256; ++i)
        block[i] = (uint16_t)prediction;
    av1_inv_txfm2d_add_16x16_c(coeff, block, 16, 0, 8);
    for (int i = 0; i < 256; ++i)
        pixels[i] = (uint8_t)block[i];
}

int quant_step(int qindex, int dc)
{
    return dc ? av1_dc_quant_QTX(qindex, 0, 8) : av1_ac_quant_QTX(qindex, 0, 8);
}

static void project(const uint8_t *start, int stride, int rows, int size, int keep,
                    const int32_t *basis, int32_t *result)
{
    int row_frequency[32][16];
    for (int y = 0; y < rows; ++y) {
        const uint8_t *samples = start + y * stride;
        for (int k = 0; k < keep; ++k) {
            int sum = 0;
            for (int x = 0; x < size; ++x)
                sum += ((int)samples[x] - 128) * basis[k * size + x];
            row_frequency[y][k] = sum;
        }
    }
    for (int y = 0; y < keep; ++y)
        for (int x = 0; x < keep; ++x) {
            int64_t sum = 0;
            for (int sy = 0; sy < size; ++sy)
                sum += (int64_t)row_frequency[sy < rows ? sy : rows - 1][x] * basis[y * size + sy];
            result[y * keep + x] = (int32_t)((sum + (1 << 23)) >> 24);
        }
}

void project_luma(const uint8_t *start, int stride, int rows,
                  const int32_t *basis, int32_t *result)
{
    project(start, stride, rows, 32, 8, basis, result);
}

void project_chroma(const uint8_t *start, int stride, int rows,
                    const int32_t *basis, int32_t *result)
{
    project(start, stride, rows, 16, 8, basis, result);
}

void project_luma16(const uint8_t *start, int stride, int rows,
                    const int32_t *basis, int32_t *result)
{
    project(start, stride, rows, 32, 16, basis, result);
}
