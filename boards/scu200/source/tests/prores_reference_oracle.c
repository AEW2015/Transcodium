/* Independent libaom reconstruction of blocks captured from the ProRes RTL. */
#include <limits.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "aom_dsp/entenc.h"
#include "av1/common/av1_common_int.h"
#include "av1/common/entropy.h"
#include "av1/common/quant_common.h"
#include "av1/common/scan.h"
#include "av1/common/txb_common.h"
#include "av1/encoder/encodetxb.h"
#include "av1/encoder/av1_quantize.h"
#include "config/aom_dsp_rtcd.h"
#include "config/av1_rtcd.h"

/* The local benchmark archive includes optional motion-search hooks. */
#if defined(__has_include)
#if __has_include("probe.h")
#include "probe.h"
int av1_probe_mode = AV1_PROBE_NATIVE;
void av1_probe_record_search(int use_rtl) { (void)use_rtl; abort(); }
void av1_probe_record_pick(void) { abort(); }
void av1_probe_record_wide(void) { abort(); }
void av1_probe_search_16x16(const uint8_t *src, int ss, const uint8_t *ref,
                           int rs, int *dy, int *dx)
{
    (void)src; (void)ss; (void)ref; (void)rs; (void)dy; (void)dx;
    abort();
}
#endif
#endif

enum { WIDTH = 1920, HEIGHT = 1080, Y_SAMPLES = WIDTH * HEIGHT, FRAMES = 3,
       FRAME_SAMPLES = Y_SAMPLES * 3 / 2, LARGEST_BLOCK = 16 * 16 };

static void require(int success, const char *message)
{
    if (!success) {
        fprintf(stderr, "%s\n", message);
        exit(EXIT_FAILURE);
    }
}

static FILE *open_file(const char *directory, const char *name, const char *mode)
{
    char path[4096];
    int count = snprintf(path, sizeof(path), "%s/%s", directory, name);
    require(count >= 0 && (size_t)count < sizeof(path), "Output path too long");
    FILE *file = fopen(path, mode);
    require(file != NULL, "Could not open oracle file");
    return file;
}

#define open_output(dir, name) open_file(dir, name, "wb")

typedef struct {
    FILE *trace;
    FRAME_CONTEXT *context;
    od_ec_enc *range;
    int chroma;
    int tile_syntax, inter, skip_context, dc_context;
} ResidualOutput;

enum { MODE_PARTITION = 512, MODE_BLOCK_SKIP = 528, MODE_Y, MODE_UV, MODE_INTER,
       MODE_SINGLE_REF, MODE_NEWMV = 538, MODE_GLOBALMV = 541, MODE_KEY_TX, MODE_INTER_TX,
       MODE_END };

static aom_cdf_prob *coefficient_cdf(FRAME_CONTEXT *fc, int chroma, int kind, int ctx,
                                    int *symbols);
static void write_mode(od_ec_enc *range, FRAME_CONTEXT *context, int address, int symbol);

static void write_symbol(od_ec_enc *range, FRAME_CONTEXT *context, int chroma,
                         int kind, int ctx, int symbol, int max)
{
    if (kind == 7) {
        od_ec_encode_bool_q15(range, symbol, 16384);
    } else {
        int symbols = 0;
        aom_cdf_prob *cdf = coefficient_cdf(context, chroma, kind, ctx, &symbols);
        require(cdf && symbols == max + 1, "Invalid coefficient CDF context");
        od_ec_encode_cdf_q15(range, symbol, cdf, symbols);
        update_cdf(cdf, symbol, symbols);
    }
}

static unsigned token(const ResidualOutput *out, int kind, int ctx, int symbol, int max)
{
    if (out->trace) fprintf(out->trace, "%d %d %d %d\n", kind, ctx, symbol, max);
    if (out->range && kind >= 0)
        write_symbol(out->range, out->context, out->chroma, kind, ctx, symbol, max);
    return kind >= 0;
}

static unsigned coeff_tokens(const ResidualOutput *out, const int32_t *levels, int n, int test)
{
    const TX_SIZE size = n == 16 ? TX_16X16 : TX_8X8;
    const int16_t *scan = get_scan(size, DCT_DCT)->scan;
    const int count = n * n;
    int eob = 0;
    for (int location = 0; location < count; location++)
        if (levels[scan[location]]) eob = location + 1;
    unsigned symbols = token(out, 0, out->tile_syntax ? out->skip_context : test % 4, !eob, 1);
    if (eob) {
        if (out->tile_syntax && n == 16)
            write_mode(out->range, out->context, out->inter ? MODE_INTER_TX : MODE_KEY_TX, 1);
        int extra;
        const int point = av1_get_eob_pos_token(eob, &extra);
        const int bits = av1_eob_offset_bits[point];
        symbols += token(out, 1, 0, point - 1, n == 16 ? 8 : 6);
        if (bits) {
            symbols += token(out, 2, point - 3, (extra >> (bits - 1)) & 1, 1);
            for (int shift = bits - 2; shift >= 0; shift--)
                symbols += token(out, 7, 0, (extra >> shift) & 1, 1);
        }
        uint8_t padded[TX_PAD_2D];
        uint8_t *magnitude = set_levels(padded, n);
        int8_t contexts[LARGEST_BLOCK];
        av1_txb_init_levels_c(levels, n, n, magnitude);
        av1_get_nz_map_contexts_c(magnitude, scan, eob, size, TX_CLASS_2D, contexts);
        for (int i = eob - 1; i >= 0; i--) {
            const int pos = scan[i];
            const int level = abs(levels[pos]);
            const int last = i == eob - 1;
            symbols += token(out, last ? 3 : 4, contexts[pos],
                             (level < 3 ? level : 3) - last, 3 - last);
            if (level > 2) {
                const int context = get_br_ctx(magnitude, pos, get_txb_bhl(size), TX_CLASS_2D);
                for (int range = level - 3, step = 0; step < 4; step++, range -= 3) {
                    symbols += token(out, 5, context, range < 3 ? range : 3, 3);
                    if (range < 3) break;
                }
            }
        }
        for (int i = 0; i < eob; i++) {
            const int value = levels[scan[i]];
            if (value == 0) continue;
            const int dc_ctx = out->tile_syntax ? out->dc_context : test % 3;
            symbols += token(out, i == 0 ? 6 : 7, i == 0 ? dc_ctx : 0, value < 0, 1);
            const int magnitude_tail = abs(value) - 14;
            if (magnitude_tail > 0) {
                int highest_bit = 0;
                for (int shifted = magnitude_tail >> 1; shifted; shifted >>= 1) highest_bit++;
                for (int zero = 0; zero < highest_bit; zero++)
                    symbols += token(out, 7, 0, 0, 1);
                for (int bit = highest_bit; bit >= 0; bit--)
                    symbols += token(out, 7, 0, (magnitude_tail >> bit) & 1, 1);
            }
        }
    }
    token(out, -1, 0, 0, 0);
    return symbols;
}

static void token_fixture(FILE *input, FILE *expected, const int32_t *levels, int n, int test)
{
    for (int row = 0; row < n; row++)
        for (int col = 0; col < n; col++)
            fprintf(input, "%d\n", levels[col * n + row]);
    const ResidualOutput output = { .trace = expected };
    coeff_tokens(&output, levels, n, test);
}

static aom_cdf_prob *coefficient_cdf(FRAME_CONTEXT *fc, int chroma, int kind, int ctx,
                                    int *symbols)
{
    const TX_SIZE tx = chroma ? TX_8X8 : TX_16X16;
#define SELECT(table, count) do { \
    if ((size_t)ctx >= sizeof(table) / sizeof((table)[0])) return NULL; \
    *symbols = count; \
    return (table)[ctx]; \
} while (0)
    switch (kind) {
        case 0: SELECT(fc->txb_skip_cdf[tx], 2);
        case 1:
            if (ctx) return NULL;
            *symbols = chroma ? 7 : 9;
            return chroma ? fc->eob_flag_cdf64[1][0] : fc->eob_flag_cdf256[0][0];
        case 2: SELECT(fc->eob_extra_cdf[tx][chroma], 2);
        case 3: SELECT(fc->coeff_base_eob_cdf[tx][chroma], 3);
        case 4: SELECT(fc->coeff_base_cdf[tx][chroma], 4);
        case 5: SELECT(fc->coeff_br_cdf[tx][chroma], 4);
        case 6: SELECT(fc->dc_sign_cdf[chroma], 2);
        default: return NULL;
    }
#undef SELECT
}

static FRAME_CONTEXT *initial_context(int qindex)
{
    AV1_COMMON params = {0};
    FRAME_CONTEXT *fc = calloc(1, sizeof(*fc));
    require(fc != NULL, "Could not allocate coefficient CDFs");
    params.fc = fc;
    params.quant_params.base_qindex = qindex;
    av1_default_coef_probs(&params);
    return fc;
}

static aom_cdf_prob *mode_cdf(FRAME_CONTEXT *context, int address, int *symbols)
{
    if (address >= MODE_PARTITION && address < MODE_BLOCK_SKIP) {
        const int index = address - MODE_PARTITION;
        *symbols = index < 4 ? 4 : 10;
        return context->partition_cdf[index];
    }
    *symbols = 2;
    if (address >= MODE_SINGLE_REF && address < MODE_NEWMV) {
        const int index = address - MODE_SINGLE_REF;
        const int selected_bits[] = { 0, 2, 3 };
        return context->single_ref_cdf[1 + index / 3][selected_bits[index % 3]];
    }
    if (address >= MODE_NEWMV && address < MODE_GLOBALMV) {
        const int newmv_context[] = { 0, 3, 5 };
        return context->newmv_cdf[newmv_context[address - MODE_NEWMV]];
    }
    switch (address) {
        case MODE_BLOCK_SKIP: return context->skip_txfm_cdfs[0];
        case MODE_Y:
            *symbols = INTRA_MODES;
            return context->kf_y_cdf[0][0];
        case MODE_UV:
            *symbols = UV_INTRA_MODES;
            return context->uv_mode_cdf[1][DC_PRED];
        case MODE_INTER: return context->intra_inter_cdf[0];
        case MODE_GLOBALMV: return context->zeromv_cdf[0];
        case MODE_KEY_TX:
            *symbols = 5;
            return context->intra_ext_tx_cdf[2][TX_16X16][DC_PRED];
        case MODE_INTER_TX: return context->inter_ext_tx_cdf[3][TX_16X16];
        default: return NULL;
    }
}

static void write_mode(od_ec_enc *range, FRAME_CONTEXT *context, int address, int symbol)
{
    int symbols = 0;
    aom_cdf_prob *cdf = mode_cdf(context, address, &symbols);
    require(cdf && symbol < symbols, "Invalid AV1 mode symbol");
    od_ec_encode_cdf_q15(range, symbol, cdf, symbols);
    update_cdf(cdf, symbol, symbols);
}

static void write_cdf_word(FILE *out, const aom_cdf_prob *cdf, int symbols, int literal)
{
    for (int i = 15; i >= 0; i--)
        fprintf(out, "%04x", cdf && i < symbols ? cdf[i] : literal && i == 0 ? 16384 : 0);
    fputc('\n', out);
}

static void write_cdf_rom(const char *directory, int qindex)
{
    FILE *out = open_output(directory, "coefficient-cdfs.hex");
    FRAME_CONTEXT *fc = initial_context(qindex);
    for (int address = 0; address < 512; address++) {
        int symbols = 0;
        int kind = (address >> 5) & 7;
        int ctx = address & 31;
        aom_cdf_prob *cdf = coefficient_cdf(fc, address >> 8, kind, ctx, &symbols);
        write_cdf_word(out, cdf, symbols, kind == 7 && ctx == 0);
    }
    require(!fclose(out), "Could not finish coefficient CDF ROM");
    free(fc);
}

static void encode_residual_tile(const char *directory, int plane, int qindex, int block_limit)
{
    char name[64];
    snprintf(name, sizeof(name), "expected-tokens-%d.txt", plane);
    FILE *input = open_file(directory, name, "r");
    FRAME_CONTEXT *fc = initial_context(qindex);
    od_ec_enc coder;
    od_ec_enc_init(&coder, 1024);
    int kind, ctx, value, maximum, blocks = 0;
    while (blocks < block_limit &&
           fscanf(input, "%d %d %d %d", &kind, &ctx, &value, &maximum) == 4) {
        if (kind == -1) blocks++;
        else {
            if (block_limit == FRAMES && (kind == 0 || kind == 6)) ctx = 0;
            write_symbol(&coder, fc, plane != 0, kind, ctx, value, maximum);
        }
    }
    require(blocks == block_limit, "Incomplete coefficient tokens");
    fclose(input);
    uint32_t bytes;
    const uint8_t *data = od_ec_enc_done(&coder, &bytes);
    require(data != NULL && bytes != 0, "Independent residual tile coder failed");
    snprintf(name, sizeof(name), "expected-%sresidual-%d.bin", block_limit == FRAMES ? "joined-" : "", plane);
    FILE *output = open_output(directory, name);
    require(fwrite(data, 1, bytes, output) == bytes && !fclose(output), "Could not save residual tile");
    od_ec_enc_clear(&coder);
    free(fc);
}

static void reconstruct_block(const int16_t *residual, uint16_t *prediction, int n,
                              const int16_t *step, const int16_t *round, const int16_t *quant,
                              int32_t *levels, int max_diagonal)
{
    int16_t scan[LARGEST_BLOCK];
    int32_t coeff[LARGEST_BLOCK], dequant[LARGEST_BLOCK];
    for (int i = 0; i < n * n; i++) scan[i] = i;
    if (n == 16) av1_fwd_txfm2d_16x16_c(residual, coeff, n, DCT_DCT, 8);
    else av1_fwd_txfm2d_8x8_c(residual, coeff, n, DCT_DCT, 8);
    av1_quantize_fp_no_qmatrix(quant, step, round, 0, scan, n * n, coeff, levels, dequant);
    for (int row = 0; row < n; row++)
        for (int col = 0; col < n; col++)
            if (row + col > max_diagonal) {
                levels[row * n + col] = 0;
                dequant[row * n + col] = 0;
            }
    if (n == 16) av1_inv_txfm2d_add_16x16_c(dequant, prediction, n, DCT_DCT, 8);
    else av1_inv_txfm2d_add_8x8_c(dequant, prediction, n, DCT_DCT, 8);
}

static void reconstruct_plane(const uint8_t *frames, int plane, const char *out,
                              int16_t *step, int16_t *round, int16_t *quant)
{
    const int n = plane == 0 ? 16 : 8;
    const int stride = plane == 0 ? WIDTH : WIDTH / 2;
    const int x = plane == 0 ? 928 : 464;
    const int y = plane == 0 ? 512 : 256;
    const int base = plane == 0 ? 0 : Y_SAMPLES + (plane - 1) * Y_SAMPLES / 4;
    int16_t residual[LARGEST_BLOCK];
    int32_t levels[LARGEST_BLOCK];
    uint16_t reconstruction[LARGEST_BLOCK];
    char name[64];
    snprintf(name, sizeof(name), "expected-levels-%d.txt", plane);
    FILE *level_out = open_output(out, name);
    snprintf(name, sizeof(name), "expected-recon-%d.bin", plane);
    FILE *recon_out = open_output(out, name);
    snprintf(name, sizeof(name), "token-input-%d.txt", plane);
    FILE *token_in = open_output(out, name);
    snprintf(name, sizeof(name), "expected-tokens-%d.txt", plane);
    FILE *token_out = open_output(out, name);
    uint64_t block_mean_sse = 0, reconstruction_sse = 0;
    for (int i = 0; i < n * n; i++)
        reconstruction[i] = 128;
    for (int frame = 0; frame < FRAMES; frame++) {
        const uint8_t *source = frames + frame * FRAME_SAMPLES + base + y * stride + x;
        int sum = 0;
        for (int row = 0; row < n; row++)
            for (int col = 0; col < n; col++) {
                uint8_t sample = source[row * stride + col];
                sum += sample;
                residual[row * n + col] = sample - reconstruction[row * n + col];
            }
        reconstruct_block(residual, reconstruction, n, step, round, quant, levels, 2 * (n - 1));
        token_fixture(token_in, token_out, levels, n, frame);
        const int mean = (sum + n * n / 2) / (n * n);
        for (int row = 0; row < n; row++)
            for (int col = 0; col < n; col++) {
                int sample = source[row * stride + col];
                int previous = sample - mean;
                int current = sample - reconstruction[row * n + col];
                block_mean_sse += previous * previous;
                reconstruction_sse += current * current;
                fprintf(level_out, "%d\n", levels[col * n + row]);
                fputc(reconstruction[col * n + row], recon_out);
            }
    }
    memset(levels, 0, sizeof(levels));
    token_fixture(token_in, token_out, levels, n, FRAMES);
    levels[0] = -15;
    levels[1] = 9;
    levels[n] = -25;
    levels[n + 1] = 4;
    levels[n*n-1] = -127;
    token_fixture(token_in, token_out, levels, n, FRAMES + 1);
    require(!fclose(token_in) && !fclose(token_out), "Could not close coefficient token results");
    require(!fclose(level_out) && !fclose(recon_out), "Could not close oracle results");
    double numer = 255.0 * 255.0 * FRAMES * n * n;
    printf("AV1_ORACLE plane=%d samples=%d block_mean_psnr=%.4f recon_psnr=%.4f\n",
           plane, FRAMES * n * n, 10 * log10(numer / block_mean_sse),
           10 * log10(numer / reconstruction_sse));
}

static int intra_dc(const uint16_t *reconstruction, int width, int height, int n, int x, int y)
{
    int total = 0, count = 0;
    if (y) {
        for (int col = 0; col < n; col++) total += reconstruction[(y - 1) * width + x + col];
        count += n;
    }
    if (x) {
        for (int row = 0; row < n; row++) {
            const int actual_row = y + row < height ? y + row : height - 1;
            total += reconstruction[actual_row * width + x - 1];
        }
        count += n;
    }
    return count ? (total + count / 2) / count : 128;
}

enum { BLOCK_COLS = WIDTH / 16, BLOCK_ROWS = (HEIGHT + 15) / 16 };
typedef struct { int8_t x, y; } MotionVector;
enum IntraMode { DC, VERTICAL, HORIZONTAL };

static int clamp_sample(int value, int extent)
{
    return value < 0 ? 0 : value >= extent ? extent - 1 : value;
}

static void choose_motion(const uint8_t *source, const uint16_t *reference, MotionVector *motion)
{
    for (int top = 0; top < HEIGHT; top += 16)
        for (int left = 0; left < WIDTH; left += 16) {
            unsigned best = UINT32_MAX;
            MotionVector mv = { 0, 0 };
            for (int dy = -4; dy <= 4; dy += 2)
                for (int dx = -4; dx <= 4; dx += 2) {
                    unsigned sad = 6 * (abs(dx) + abs(dy));
                    for (int y = top; y < top + 16 && y < HEIGHT; y += 2)
                        for (int x = left; x < left + 16; x += 2) {
                            const int rx = clamp_sample(x + dx, WIDTH);
                            const int ry = clamp_sample(y + dy, HEIGHT);
                            sad += abs(source[y * WIDTH + x] - reference[ry * WIDTH + rx]);
                        }
                    if (sad < best) {
                        best = sad;
                        mv = (MotionVector){ dx, dy };
                    }
                }
            motion[(top / 16) * BLOCK_COLS + left / 16] = mv;
        }
}

static enum IntraMode choose_intra(const uint8_t *source, const uint16_t *reconstruction,
                                   int width, int height, int n, int x, int y, int dc)
{
    unsigned dc_sad = 0, vertical_sad = 32, horizontal_sad = 32;
    for (int row = 0; row < n && y + row < height; row += 2)
        for (int col = 0; col < n; col += 2) {
            const int current = source[(y + row) * width + x + col];
            dc_sad += abs(current - dc);
            vertical_sad += abs(current - reconstruction[(y - 1) * width + x + col]);
            horizontal_sad += abs(current - reconstruction[(y + row) * width + x - 1]);
        }
    if (vertical_sad >= dc_sad && horizontal_sad >= dc_sad) return DC;
    return vertical_sad < horizontal_sad ? VERTICAL : HORIZONTAL;
}

static unsigned screen_plane(const uint8_t *source, uint16_t *reconstruction, int plane, int first,
                             const int16_t *step, const int16_t *round, const int16_t *quant,
                             const ResidualOutput *output, const uint16_t *reference,
                             const MotionVector *motion)
{
    const int width = plane == 0 ? WIDTH : WIDTH / 2;
    const int height = plane == 0 ? HEIGHT : HEIGHT / 2;
    const int n = plane == 0 ? 16 : 8;
    const int max_diagonal = motion ? 10 * n / 16 : 2 * (n - 1);
    int16_t residual[LARGEST_BLOCK];
    uint16_t block[LARGEST_BLOCK];
    int32_t levels[LARGEST_BLOCK];
    unsigned plane_symbols = 0;
    for (int y = 0; y < height; y += n)
        for (int x = 0; x < width; x += n) {
            const int dc = first ? intra_dc(reconstruction, width, height, n, x, y) : 0;
            const enum IntraMode mode = first && motion && plane == 0 && x && y ?
                choose_intra(source, reconstruction, width, height, n, x, y, dc) : DC;
            const MotionVector mv = motion ? motion[(y / n) * BLOCK_COLS + x / n] :
                (MotionVector){ 0, 0 };
            const int dx = plane ? mv.x / 2 : mv.x;
            const int dy = plane ? mv.y / 2 : mv.y;
            for (int row = 0; row < n; row++) {
                const int actual_row = clamp_sample(y + row, height);
                const int ry = clamp_sample(actual_row + dy, height);
                for (int col = 0; col < n; col++) {
                    const int sample = actual_row * width + x + col;
                    const int rx = clamp_sample(x + col + dx, width);
                    int predictor = first ? dc : reference[ry * width + rx];
                    if (mode == VERTICAL) predictor = reconstruction[(y - 1) * width + x + col];
                    if (mode == HORIZONTAL) predictor = reconstruction[actual_row * width + x - 1];
                    block[row * n + col] = predictor;
                    residual[row * n + col] = source[sample] - block[row * n + col];
                }
            }
            reconstruct_block(residual, block, n, step, round, quant, levels, max_diagonal);
            plane_symbols += coeff_tokens(output, levels, n, 0);
            for (int row = 0; row < n && y + row < height; row++)
                for (int col = 0; col < n; col++)
                    reconstruction[(y + row) * width + x + col] = block[row * n + col];
        }
    return plane_symbols;
}

static void screen_raster(const char *input_path, const char *output_path, int qindex,
                          const int16_t *step, const int16_t *round, const int16_t *quant,
                          int use_motion)
{
    FILE *input = fopen(input_path, "rb");
    require(input != NULL, "Cannot open raster input");
    FILE *output = fopen(output_path, "wb");
    require(output != NULL, "Cannot open raster result");
    uint8_t *samples = malloc(FRAME_SAMPLES);
    uint16_t *reconstruction = calloc(FRAME_SAMPLES, sizeof(*reconstruction));
    uint16_t *reference = calloc(FRAME_SAMPLES, sizeof(*reference));
    MotionVector motion[BLOCK_COLS * BLOCK_ROWS] = {{ 0, 0 }};
    const int plane_offset[] = { 0, Y_SAMPLES, Y_SAMPLES * 5 / 4 };
    require(samples && reconstruction && reference, "Could not allocate raster frame stores");
    fprintf(output, "YUV4MPEG2 W1920 H1080 F30:1 Ip A1:1 C420jpeg\n");
    for (int frame = 0; frame < FRAMES; frame++) {
        unsigned plane_symbols[3];
        uint32_t residual_bytes = 0;
        require(fread(samples, 1, FRAME_SAMPLES, input) == FRAME_SAMPLES, "Short raster input");
        if (use_motion && frame) choose_motion(samples, reference, motion);
        for (int plane = 0; plane < 3; plane++) {
            FRAME_CONTEXT *fc = initial_context(qindex);
            od_ec_enc coder;
            od_ec_enc_init(&coder, 1024);
            const ResidualOutput residual = { .context = fc, .range = &coder, .chroma = plane != 0 };
            plane_symbols[plane] =
                screen_plane(samples + plane_offset[plane], reconstruction + plane_offset[plane],
                             plane, frame == 0, step, round, quant, &residual,
                             reference + plane_offset[plane], use_motion ? motion : NULL);
            uint32_t bytes;
            require(od_ec_enc_done(&coder, &bytes) != NULL, "Raster residual coder failed");
            residual_bytes += bytes;
            od_ec_enc_clear(&coder);
            free(fc);
        }
        printf("AV1_RASTER_SCREEN qindex=%d frame=%d y_symbols=%u u_symbols=%u v_symbols=%u"
               " residual_bytes=%u\n", qindex, frame, plane_symbols[0], plane_symbols[1],
               plane_symbols[2], residual_bytes);
        for (int i = 0; i < FRAME_SAMPLES; i++) samples[i] = (uint8_t)reconstruction[i];
        fputs("FRAME\n", output);
        require(fwrite(samples, 1, FRAME_SAMPLES, output) == FRAME_SAMPLES, "Short raster output");
        uint16_t *old = reference;
        reference = reconstruction;
        reconstruction = old;
    }
    require(fgetc(input) == EOF && !ferror(input), "Extra or unreadable raster input");
    require(!fclose(input) && !fclose(output), "Could not close raster files");
    free(samples);
    free(reference);
    free(reconstruction);
}

enum { CROP_WIDTH = 128, CROP_X = 864, CROP_Y = 480 };

static void fixed_block_modes(od_ec_enc *range, FRAME_CONTEXT *cdf, int tile_x, int y, int inter)
{
    const int available = (tile_x != 0) * 2 + (y != 0);
    if (tile_x % 64 == 0 && y % 64 == 0)
        write_mode(range, cdf, MODE_PARTITION + 12 + available, PARTITION_SPLIT);
    if (tile_x % 32 == 0 && y % 32 == 0)
        write_mode(range, cdf, MODE_PARTITION + 8 + available, PARTITION_SPLIT);
    write_mode(range, cdf, MODE_PARTITION + 4, PARTITION_NONE);
    write_mode(range, cdf, MODE_BLOCK_SKIP, 0);
    if (!inter) {
        write_mode(range, cdf, MODE_Y, DC_PRED);
        write_mode(range, cdf, MODE_UV, UV_DC_PRED);
    } else {
        const int ref = MODE_SINGLE_REF + (available ? 3 : 0);
        write_mode(range, cdf, MODE_INTER, 1);
        for (int bit = 0; bit < 3; bit++) write_mode(range, cdf, ref + bit, 0);
        write_mode(range, cdf, MODE_NEWMV + (tile_x != 0) + (y != 0), 1);
        write_mode(range, cdf, MODE_GLOBALMV, 0);
    }
}

static void fixed_tile_picture(const uint8_t *source, const uint16_t *reference,
                               uint16_t *reconstruction, int frame, int tile, int picture_width,
                               int picture_height, int origin, int tile_width, int qindex, const int16_t *step,
                               const int16_t *round, const int16_t *quant, const char *directory)
{
    typedef struct { int nonzero, sign; } Neighbor;
    Neighbor above[3][WIDTH/16] = {{{0}}}, left[3][4] = {{{0}}};
    const int superblock_columns = tile_width / 64;
    FRAME_CONTEXT *cdf = initial_context(qindex);
    av1_init_mode_probs(cdf);
    od_ec_enc range;
    od_ec_enc_init(&range, 1024);
    for (int i = 0; i < tile_width*picture_height/256; i++) {
        const int block_col = 4*((i/16)%superblock_columns) + 2*((i/4)%2) + i%2;
        const int block_row = 2*((i/8)%2) + (i/2)%2;
        const int x = origin + block_col*16, y = (i/16/superblock_columns)*64 + block_row*16;
        fixed_block_modes(&range, cdf, x - origin, y, frame != 0);
        for (int plane = 0; plane < 3; plane++) {
            const int scale = plane ? 2 : 1, width = picture_width/scale, n = 16/scale;
            const int crop_luma = picture_width*picture_height;
            const int offset = plane ? crop_luma + (plane-1)*crop_luma/4 : 0;
            const int px = x/scale, py = y/scale, x_in_tile = block_col*n;
            const int dc = frame ? 0 : intra_dc(reconstruction + offset + origin/scale, width,
                                                picture_height/scale, n, x_in_tile, py);
            int16_t residual[LARGEST_BLOCK];
            uint16_t temp[LARGEST_BLOCK];
            int32_t levels[LARGEST_BLOCK];
            for (int row = 0; row < n; row++)
                for (int col = 0; col < n; col++) {
                    const int address = offset + (py+row)*width + px+col;
                    temp[row*n+col] = frame ? reference[address] : dc;
                    residual[row*n+col] = source[address] - temp[row*n+col];
                }
            reconstruct_block(residual, temp, n, step, round, quant, levels, 2*(n-1));
            const Neighbor top = above[plane][block_col];
            const Neighbor west = block_col ? left[plane][block_row] : (Neighbor){0};
            const int sign_sum = top.sign + west.sign;
            const ResidualOutput symbols = {
                .context = cdf, .range = &range, .chroma = plane != 0,
                .tile_syntax = 1, .inter = frame != 0,
                .skip_context = plane ? 7 + top.nonzero + west.nonzero : 0,
                .dc_context = sign_sum < 0 ? 1 : sign_sum > 0 ? 2 : 0,
            };
            coeff_tokens(&symbols, levels, n, 0);
            Neighbor neighbor = { .nonzero = 0, .sign = (levels[0] > 0) - (levels[0] < 0) };
            for (int i = 0; i < n*n; i++) neighbor.nonzero |= levels[i] != 0;
            above[plane][block_col] = neighbor;
            left[plane][block_row] = neighbor;
            for (int row = 0; row < n; row++)
                for (int col = 0; col < n; col++)
                    reconstruction[offset + (py+row)*width+px+col] = temp[row*n+col];
        }
    }
    uint32_t length;
    const uint8_t *payload = od_ec_enc_done(&range, &length);
    char name[64];
    snprintf(name, sizeof(name), "tile-%d-%d.bin", frame, tile);
    FILE *output = open_output(directory, name);
    require(payload && length && fwrite(payload, 1, length, output) == length && !fclose(output),
            "Could not emit fixed-mode tile");
    printf("AV1_FIXED_TILE_ORACLE frame=%d tile=%d bytes=%u\n",frame,tile,length);
    od_ec_enc_clear(&range);
    free(cdf);
}

static void fixed_tile_fixture(FILE *input, int frame_count, const char *out, int picture_height, int qindex,
                               int tile_count, const int16_t *step, const int16_t *round, const int16_t *quant)
{
    const int full_picture = picture_height > HEIGHT;
    const int picture_width = full_picture ? WIDTH : CROP_WIDTH;
    const int visible_height = full_picture ? HEIGHT : picture_height;
    const int crop_x = full_picture ? 0 : CROP_X, crop_y = full_picture ? 0 : CROP_Y;
    const int split = full_picture ? 1024 : 64;
    const int two_widths[] = {split, picture_width - split};
    const int four_widths[] = {512, 512, 448, 448};
    const int *tile_widths = tile_count == 4 ? four_widths : two_widths;
    FRAME_CONTEXT *cdf = initial_context(qindex);
    av1_init_mode_probs(cdf);
    FILE *rom = open_output(out, "fixed-cdfs.hex");
    for (int address = 0; address < MODE_END; address++) {
        int symbols = 0;
        const int kind = (address >> 5) & 7, ctx = address & 31;
        aom_cdf_prob *values = address < MODE_PARTITION ?
            coefficient_cdf(cdf, address >> 8, kind, ctx, &symbols) :
            mode_cdf(cdf, address, &symbols);
        write_cdf_word(rom, values, symbols, address < MODE_PARTITION && kind == 7 && ctx == 0);
    }
    require(!fclose(rom), "Could not close fixed-mode CDF ROM");
    free(cdf);
    FILE *source_out = frame_count == FRAMES ? open_output(out,"crop.i420") : NULL;
    FILE *recon_out = open_output(out,"tile-recon.i420");
    const size_t crop_luma = picture_width*picture_height, crop_samples = crop_luma*3/2;
    uint8_t *input_frame = malloc(FRAME_SAMPLES);
    uint8_t *source = malloc(crop_samples);
    uint16_t *reference = calloc(crop_samples, sizeof(*reference));
    uint16_t *reconstruction = malloc(crop_samples*sizeof(*reconstruction));
    require(input_frame && source && reference && reconstruction, "Could not allocate crop surfaces");
    for (int frame = 0; frame < frame_count; frame++) {
        require(fread(input_frame, 1, FRAME_SAMPLES, input) == FRAME_SAMPLES, "Short fixed-mode oracle input");
        for (int plane = 0; plane < 3; plane++) {
            const int div = plane ? 2 : 1;
            const int input_offset = plane ? Y_SAMPLES + (plane-1)*Y_SAMPLES/4 : 0;
            const int output_offset = plane ? crop_luma + (plane-1)*crop_luma/4 : 0;
            for (int row = 0; row < picture_height/div; row++) {
                uint8_t *line = source + output_offset + row*picture_width/div;
                if (row < visible_height/div)
                    memcpy(line, input_frame + input_offset + (crop_y/div+row)*(WIDTH/div) + crop_x/div,
                           picture_width/div);
                else
                    memset(line, 128, picture_width/div);
            }
        }
        if (source_out)
            require(fwrite(source, 1, crop_samples, source_out) == crop_samples, "Short crop write");
        for (int tile = 0, origin = 0; tile < tile_count; tile++) {
            fixed_tile_picture(source, reference, reconstruction, frame, tile, picture_width,
                               picture_height, origin, tile_widths[tile], qindex, step, round, quant, out);
            origin += tile_widths[tile];
        }
        for (size_t i = 0; i < crop_samples; i++) {
            reference[i] = reconstruction[i];
            source[i] = (uint8_t)reference[i];
        }
        require(fwrite(source, 1, crop_samples, recon_out) == crop_samples, "Short reconstruction write");
    }
    require(fgetc(input) == EOF && !ferror(input), "Unexpected extra fixed-mode oracle input");
    if (source_out) require(!fclose(source_out), "Could not close crop output");
    require(!fclose(recon_out), "Could not close fixed-mode reconstruction");
    free(input_frame);
    free(source);
    free(reference);
    free(reconstruction);
}

int main(int argc, char **argv)
{
    const int motion = argc == 5 && !strcmp(argv[2], "--raster-motion");
    const int raster = argc == 5 && !strcmp(argv[2], "--raster");
    const int tile = argc >= 5 && argc <= 8 && !strcmp(argv[2], "--fixed-tile");
    require(argc == 3 || argc == 4 || raster || motion || tile,
            "Usage: reference_oracle QINDEX {OUT_DIR [scaled.i420] | "
            "{--raster|--raster-motion} scaled.i420 output.y4m | "
            "--fixed-tile OUT_DIR scaled.i420 [64|128|1088] [FRAMES] [2|4]}");
    char *end;
    long qindex = strtol(argv[1], &end, 10);
    require(end != argv[1] && !*end && qindex >= 1 && qindex <= 255, "Invalid AV1 qindex");
    aom_dsp_rtcd();
    av1_rtcd();
    int16_t step[2] = { av1_dc_quant_QTX((int)qindex, 0, AOM_BITS_8),
                        av1_ac_quant_QTX((int)qindex, 0, AOM_BITS_8) };
    int16_t round[2] = { step[0] / 2, step[1] / 2 };
    int16_t quant[2] = { 65536 / step[0], 65536 / step[1] };
    if (raster || motion) {
        screen_raster(argv[3], argv[4], (int)qindex, step, round, quant, motion);
        return 0;
    }
    const char *out = tile ? argv[3] : argv[2];
    FILE *factors = open_output(out, "quant.txt");
    fprintf(factors, "%d %d %d %d %d %d\n", round[0], round[1], quant[0], quant[1],
            step[0], step[1]);
    require(fclose(factors) == 0, "Could not close quant factors");
    if (tile) {
        require(argc == 5 || !strcmp(argv[5], "64") || !strcmp(argv[5], "128") ||
                !strcmp(argv[5], "1088"),
                "The fixed-mode oracle requires a supported whole-superblock geometry");
        const int crop_height = argc >= 6 ? atoi(argv[5]) : 64;
        const long count = argc >= 7 ? strtol(argv[6], &end, 10) : FRAMES;
        require((argc < 7 || (end != argv[6] && !*end)) && count >= 1 && count <= INT_MAX,
                "Invalid fixed-mode frame count");
        require(argc < 8 || !strcmp(argv[7], "2") || (crop_height == 1088 && !strcmp(argv[7], "4")),
                "Four fixed tile columns require a full 1088-row picture");
        const int tile_count = argc == 8 ? atoi(argv[7]) : 2;
        FILE *input = fopen(argv[4], "rb");
        require(input != NULL, "Could not open fixed-mode oracle input");
        fixed_tile_fixture(input, (int)count, out, crop_height, (int)qindex, tile_count, step, round, quant);
        require(!fclose(input), "Could not close fixed-mode oracle input");
        return 0;
    }
    if (argc == 4) {
        uint8_t *frames = malloc(FRAMES * FRAME_SAMPLES);
        require(frames != NULL, "Could not allocate oracle input frames");
        FILE *input = fopen(argv[3], "rb");
        require(input && fread(frames, FRAME_SAMPLES, FRAMES, input) == FRAMES &&
                fgetc(input) == EOF && !ferror(input), "Could not read exactly three I420 frames");
        fclose(input);
        write_cdf_rom(argv[2], (int)qindex);
        for (int plane = 0; plane < 3; plane++) {
            reconstruct_plane(frames, plane, argv[2], step, round, quant);
            encode_residual_tile(argv[2], plane, (int)qindex, FRAMES);
            encode_residual_tile(argv[2], plane, (int)qindex, FRAMES + 2);
        }
        free(frames);
    }
    return 0;
}
