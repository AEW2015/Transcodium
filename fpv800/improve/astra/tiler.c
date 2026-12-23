/* Native 854x480 I420 to 1792 Morton-ordered records. The Python owner
 * pre-fills the destination, including cropped pixels, spare records and
 * guard page with 128 once. All active pixel positions change every call. */
#include <stdint.h>
#include <string.h>

static inline void tile(const uint8_t *restrict src, uint8_t *restrict dst,
                        const unsigned stride) {
    const unsigned w = 854, h = 480;
    for (unsigned y = 0; y < h; y += 64) {
        for (unsigned x = 0; x < w; x += 64) {
            for (unsigned b = 0; b < 16; ++b, dst += stride) {
                const unsigned bx = x + (b & 1) * 16 + (b & 4) * 8;
                const unsigned by = y + (b & 2) * 8 + (b & 8) * 4;
                if (bx >= w || by >= h) continue;
                const uint8_t *l = src + by*w + bx;
                const uint8_t *u = src + w*h + by/2*(w/2) + bx/2;
                const uint8_t *v = u + w*h/4;
                /* Width leaves exactly 6 luma and 3 chroma samples. */
                if (bx + 16 <= w) {
                    for (unsigned j = 0; j < 16; ++j) memcpy(dst + j*16, l + j*w, 16);
                    for (unsigned j = 0; j < 8; ++j) {
                        memcpy(dst + 256 + j*8, u + j*(w/2), 8);
                        memcpy(dst + 320 + j*8, v + j*(w/2), 8);
                    }
                } else {
                    for (unsigned j = 0; j < 16; ++j) memcpy(dst + j*16, l + j*w, 6);
                    for (unsigned j = 0; j < 8; ++j) {
                        memcpy(dst + 256 + j*8, u + j*(w/2), 3);
                        memcpy(dst + 320 + j*8, v + j*(w/2), 3);
                    }
                }
            }
        }
    }
}
void tile0(const uint8_t *src, uint8_t *dst)  { tile(src, dst, 384); }
void tile32(const uint8_t *src, uint8_t *dst) { tile(src, dst, 512); }
void tile64(const uint8_t *src, uint8_t *dst) { tile(src, dst, 640); }
