// Export the exact default coefficient CDFs and exercise libaom tile coding.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "aom_dsp/entenc.h"
#include "aom_dsp/prob.h"
#include "av1/common/av1_common_int.h"
#include "av1/common/entropy.h"
#include "av1/common/txb_common.h"

enum { EOB_FLAG, EOB_EXTRA, BASE_EOB, BASE, BASE_RANGE, DC_SIGN, BYPASS, TXB_SKIP, CDF_COUNT };
static const int context_counts[CDF_COUNT] = {
  1, EOB_COEF_CONTEXTS, SIG_COEF_CONTEXTS_EOB, SIG_COEF_CONTEXTS_2D,
  LEVEL_CONTEXTS, DC_SIGN_CONTEXTS, 1, TXB_SKIP_CONTEXTS
};
static const int small_order[] = { EOB_EXTRA, BASE_EOB, BASE, BASE_RANGE };
static FRAME_CONTEXT probabilities;
static uint32_t random_state = UINT32_C(0x7234b109);

static uint32_t random_next(void) {
  random_state = UINT32_C(1664525) * random_state + UINT32_C(1013904223);
  return random_state;
}

static void reset_context(int qindex) {
  static AV1_COMMON common;
  common.fc = &probabilities;
  common.quant_params.base_qindex = qindex;
  av1_default_coef_probs(&common);
}

static aom_cdf_prob *select_row(int kind, int size32, int chroma, int ctx, int *alphabet) {
  const int tx = get_txsize_entropy_ctx(size32 ? TX_32X32 : TX_16X16);
  switch (kind) {
    case EOB_FLAG:
      *alphabet = size32 ? 11 : 9;
      return size32 ? probabilities.eob_flag_cdf1024[chroma][0] : probabilities.eob_flag_cdf256[chroma][0];
    case EOB_EXTRA:
      *alphabet = 2;
      return probabilities.eob_extra_cdf[tx][chroma][ctx];
    case BASE_EOB:
      *alphabet = 3;
      return probabilities.coeff_base_eob_cdf[tx][chroma][ctx];
    case BASE:
      *alphabet = 4;
      return probabilities.coeff_base_cdf[tx][chroma][ctx];
    case BASE_RANGE:
      *alphabet = 4;
      return probabilities.coeff_br_cdf[tx][chroma][ctx];
    case DC_SIGN:
      *alphabet = 2;
      return probabilities.dc_sign_cdf[chroma][ctx];
    case BYPASS:
      *alphabet = 2;
      return NULL;
    case TXB_SKIP:
      *alphabet = 2;
      return probabilities.txb_skip_cdf[tx][ctx];
    default:
      abort();
  }
}

static void print_row(int address, int addr_width, int lanes, int kind, int size32, int chroma, int ctx) {
  int alphabet;
  aom_cdf_prob *values = select_row(kind, size32, chroma, ctx, &alphabet);
  if (values[alphabet - 1] != 0 || values[alphabet] != 0) abort();
  printf("        %d'd%d: return %d'h", addr_width, address, lanes * 16);
  for (int index = lanes - 1; index >= 0; --index)
    printf("%04x", index < alphabet - 1 ? values[index] : 0);
  puts(";");
}

static void generate_rom(void) {
  static const int representative_qindex[] = { 0, 21, 61, 121 };
  puts("// Generated from libaom 3.8.2 coefficient probability tables.");
  puts("// See ../quality/LICENSE.libaom and https://aomedia.org/license/patent.");
  puts("function automatic logic [47:0] small_default(input logic [10:0] address);");
  puts("    case (address)");
  int address = 0;
  for (int bucket = 0; bucket < 4; ++bucket) {
    reset_context(representative_qindex[bucket]);
    for (int size32 = 0; size32 < 2; ++size32) {
      for (int chroma = 0; chroma < 2; ++chroma) {
        for (size_t group = 0; group < sizeof(small_order) / sizeof(small_order[0]); ++group) {
          const int kind = small_order[group];
          for (int ctx = 0; ctx < context_counts[kind]; ++ctx)
            print_row(address++, 11, 3, kind, size32, chroma, ctx);
        }
      }
    }
    for (int size32 = 0; size32 < 2; ++size32)
      for (int ctx = 0; ctx < TXB_SKIP_CONTEXTS; ++ctx)
        print_row(address++, 11, 3, TXB_SKIP, size32, 0, ctx);
    for (int chroma = 0; chroma < 2; ++chroma)
      for (int ctx = 0; ctx < DC_SIGN_CONTEXTS; ++ctx)
        print_row(address++, 11, 3, DC_SIGN, 0, chroma, ctx);
  }
  puts("        default: return '0;");
  puts("    endcase");
  puts("endfunction\n");
  puts("function automatic logic [159:0] eob_default(input logic [3:0] address);");
  puts("    case (address)");
  address = 0;
  for (int bucket = 0; bucket < 4; ++bucket) {
    reset_context(representative_qindex[bucket]);
    for (int size32 = 0; size32 < 2; ++size32)
      for (int chroma = 0; chroma < 2; ++chroma)
        print_row(address++, 4, 10, EOB_FLAG, size32, chroma, 0);
  }
  puts("        default: return '0;");
  puts("    endcase");
  puts("endfunction");
}

static void encode_event(od_ec_enc *range, int updates, int kind, int size32, int chroma, int ctx, int symbol) {
  int alphabet;
  aom_cdf_prob *row = select_row(kind, size32, chroma, ctx, &alphabet);
  const int before = symbol == 0 ? 32768 : row ? row[symbol - 1] : 16384;
  const int after = row ? row[symbol] : symbol == 0 ? 16384 : 0;
  printf("S %d %d %d %d %d %d %d %d\n", kind, size32, chroma, ctx, symbol, alphabet, before, after);
  if (row) {
    od_ec_encode_cdf_q15(range, symbol, row, alphabet);
    if (updates) update_cdf(row, symbol, alphabet);
  } else {
    od_ec_encode_bool_q15(range, symbol, 16384);
  }
}

static void begin_tile(od_ec_enc *range, int qindex, int updates) {
  reset_context(qindex);
  od_ec_enc_init(range, 8192);
  printf("T %d %d\n", qindex, updates);
}

static void finish_tile(od_ec_enc *range) {
  uint32_t bytes;
  const uint8_t *coded = od_ec_enc_done(range, &bytes);
  if (!coded || !bytes) abort();
  printf("D %u ", bytes);
  for (uint32_t index = 0; index < bytes; ++index) printf("%02x", coded[index]);
  puts("");
  od_ec_enc_clear(range);
}

static void directed_tile(int qindex, int updates, int repeats) {
  od_ec_enc range;
  begin_tile(&range, qindex, updates);
  for (int size32 = 0; size32 < 2; ++size32) {
    for (int chroma = 0; chroma < 2; ++chroma) {
      for (int kind = 0; kind < CDF_COUNT; ++kind) {
        const int contexts = kind == EOB_EXTRA && !size32 ? 7 : context_counts[kind];
        for (int ctx = 0; ctx < contexts; ++ctx) {
          int alphabet;
          (void)select_row(kind, size32, chroma, ctx, &alphabet);
          for (int repeat = 0; repeat < repeats; ++repeat) {
            const int value = repeat < 4 ? 0 : (int)((random_next() >> 16) % alphabet);
            encode_event(&range, updates, kind, size32, chroma, ctx, value);
          }
        }
      }
    }
  }
  finish_tile(&range);
}

// Join streams already obtained from av1_write_coeffs_txb and switch size
// across block boundaries while sharing the current tile's adaptive context.
static void reference_blocks(FILE *aom_events, od_ec_enc *range, int size32, int count) {
  for (int block = 0; block < count; ++block) {
    int eob, chroma, sign_ctx, camera;
    char record;
    if (fscanf(aom_events, " %c %d %d %d %d", &record, &eob, &chroma, &sign_ctx, &camera) != 5 || record != 'B') abort();
    (void)sign_ctx;
    (void)camera;
    encode_event(range, 1, TXB_SKIP, size32, chroma, block % TXB_SKIP_CONTEXTS, eob == 0);
    for (int index = 0; index < eob; ++index) {
      int scan, x, y, level;
      if (fscanf(aom_events, " %c %d %d %d %d", &record, &scan, &x, &y, &level) != 5 || record != 'C') abort();
    }
    while (fscanf(aom_events, " %c", &record) == 1 && record == 'S') {
      int kind, ctx, value, alphabet, plane;
      if (fscanf(aom_events, "%d %d %d %d %d", &kind, &ctx, &value, &alphabet, &plane) != 5 || plane != chroma) abort();
      encode_event(range, 1, kind, size32, chroma, ctx, value);
    }
    if (record != 'D') abort();
  }
}

static void seek_camera_blocks(FILE *events) {
  char line[256];
  for (;;) {
    const long position = ftell(events);
    int eob, chroma, sign_context, camera;
    if (position < 0 || !fgets(line, sizeof(line), events)) abort();
    if (sscanf(line, "B %d %d %d %d", &eob, &chroma, &sign_context, &camera) == 4 && camera) {
      if (fseek(events, position, SEEK_SET)) abort();
      return;
    }
  }
}

static int external_tile(const char *qindex_text, const char *updates_text, const char *path) {
  char *end;
  const long qindex = strtol(qindex_text, &end, 10);
  if (!*qindex_text || *end || qindex < 0 || qindex > 255) return 1;
  if (strcmp(updates_text, "0") != 0 && strcmp(updates_text, "1") != 0) return 1;
  FILE *input = fopen(path, "r");
  if (!input) return 1;
  const int updates = updates_text[0] != '0';
  od_ec_enc range;
  begin_tile(&range, (int)qindex, updates);
  char record;
  int kind, size32, chroma, ctx, value, alphabet;
  while (fscanf(input, " %c", &record) == 1) {
    if (record != 'S' || fscanf(input, "%d %d %d %d %d %d",
                               &kind, &size32, &chroma, &ctx, &value, &alphabet) != 6 ||
        kind < 0 || kind >= CDF_COUNT || size32 < 0 || size32 > 1 || chroma < 0 || chroma > 1 ||
        ctx < 0 || ctx >= (kind == EOB_EXTRA && !size32 ? 7 : context_counts[kind])) {
      fclose(input);
      od_ec_enc_clear(&range);
      return 1;
    }
    int expect_alphabet;
    (void)select_row(kind, size32, chroma, ctx, &expect_alphabet);
    if (alphabet != expect_alphabet || value < 0 || value >= alphabet) {
      fclose(input);
      od_ec_enc_clear(&range);
      return 1;
    }
    encode_event(&range, updates, kind, size32, chroma, ctx, value);
  }
  fclose(input);
  finish_tile(&range);
  return 0;
}

int main(int argc, char **argv) {
  if (argc == 2 && strcmp(argv[1], "rom") == 0) {
    generate_rom();
    return 0;
  }
  if (argc == 5 && strcmp(argv[1], "events") == 0)
    return external_tile(argv[2], argv[3], argv[4]);
  if (argc != 1 && argc != 3) return 1;
  directed_tile(20, 0, 8);
  directed_tile(21, 1, 38);
  directed_tile(60, 1, 38);
  directed_tile(61, 0, 8);
  directed_tile(120, 1, 38);
  directed_tile(121, 1, 38);
  directed_tile(0, 1, 38);
  directed_tile(255, 0, 8);
  if (argc == 3) {
    FILE *size16 = fopen(argv[1], "r");
    FILE *size32 = fopen(argv[2], "r");
    if (!size16 || !size32) return 1;
    // Replay the first 128 cached camera blocks after their directed fixtures.
    seek_camera_blocks(size16);
    seek_camera_blocks(size32);
    for (int tile = 0; tile < 4; ++tile) {
      od_ec_enc range;
      begin_tile(&range, 100, 1);
      for (int block = 0; block < 32; ++block) {
        reference_blocks(size32, &range, 1, 1);
        reference_blocks(size16, &range, 0, 1);
      }
      finish_tile(&range);
    }
    fclose(size16);
    fclose(size32);
  }
  return 0;
}
