// Exercise libaom's real coefficient writer and observe its arithmetic events.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "av1/common/quant_common.h"
#include "av1/common/scan.h"
#include "av1/common/txb_common.h"
#include "av1/encoder/encodetxb.h"
#include "config/av1_rtcd.h"
#include "av1_coeff_events_ref.h"

enum { EOB_FLAG, EOB_EXTRA, BASE_EOB, BASE, BASE_RANGE, DC_SIGN, BYPASS };
static FRAME_CONTEXT context;
static TX_SIZE tx;
static int tx_context;
static int chroma;
static int skip_symbol;
static int eob;
static Av1ReferenceCoeffEventCallback emit_event;
static void *emit_opaque;

static void event(int kind, int ctx, int value, int alphabet) {
  emit_event(emit_opaque, kind, ctx, value, alphabet, chroma);
}

void __wrap_od_ec_encode_cdf_q15(od_ec_enc *encoder, int value,
                                 const uint16_t *cdf, int alphabet) {
  (void)encoder;
  if (cdf == context.txb_skip_cdf[tx_context][0]) {
    if (skip_symbol++ || value != !eob || alphabet != 2) abort();
    return;
  }
  if (cdf == (tx == TX_32X32 ? context.eob_flag_cdf1024[chroma][0]
                            : context.eob_flag_cdf256[chroma][0])) {
    event(EOB_FLAG, 0, value, alphabet);
    return;
  }
  for (int i = 0; i < EOB_COEF_CONTEXTS; ++i) {
    if (cdf == context.eob_extra_cdf[tx_context][chroma][i]) {
      event(EOB_EXTRA, i, value, alphabet);
      return;
    }
  }
  for (int i = 0; i < SIG_COEF_CONTEXTS_EOB; ++i) {
    if (cdf == context.coeff_base_eob_cdf[tx_context][chroma][i]) {
      event(BASE_EOB, i, value, alphabet);
      return;
    }
  }
  for (int i = 0; i < SIG_COEF_CONTEXTS; ++i) {
    if (cdf == context.coeff_base_cdf[tx_context][chroma][i]) {
      event(BASE, i, value, alphabet);
      return;
    }
  }
  for (int i = 0; i < LEVEL_CONTEXTS; ++i) {
    if (cdf == context.coeff_br_cdf[tx_context][chroma][i]) {
      event(BASE_RANGE, i, value, alphabet);
      return;
    }
  }
  for (int i = 0; i < DC_SIGN_CONTEXTS; ++i) {
    if (cdf == context.dc_sign_cdf[chroma][i]) {
      event(DC_SIGN, i, value, alphabet);
      return;
    }
  }
  fputs("unexpected libaom CDF in standalone coefficient writer\n", stderr);
  abort();
}

void __wrap_od_ec_encode_bool_q15(od_ec_enc *encoder, int val, unsigned p) {
  (void)encoder;
  if (p != 16384) abort();
  event(BYPASS, 0, val, 2);
}

static int find_eob(int size, const int16_t *scan, const tran_low_t *coefficients) {
  for (int index = size * size - 1; index >= 0; --index)
    if (coefficients[scan[index]] != 0) return index + 1;
  return 0;
}

int av1_reference_coeff_events(int size, int32_t *coefficients, int plane_class,
                               int sign_context, Av1ReferenceCoeffEventCallback callback,
                               void *opaque) {
  static AV1_COMMON common;
  static MACROBLOCK macroblock;
  static MB_MODE_INFO mbmi;
  static MB_MODE_INFO *mode_info = &mbmi;
  static MB_MODE_INFO_EXT_FRAME extended;
  static TX_TYPE tx_type = DCT_DCT;
  CB_COEFF_BUFFER buffer = { 0 };
  aom_writer writer = { 0 };
  if ((size != 16 && size != 32) || !coefficients || !callback ||
      plane_class < 0 || plane_class > 1 || sign_context < 0 || sign_context > 2) return -1;
  av1_rtcd();
  tx = size == 32 ? TX_32X32 : TX_16X16;
  tx_context = get_txsize_entropy_ctx(tx);
  const int16_t *scan = av1_scan_orders[tx][DCT_DCT].scan;
  uint16_t eob_value = (uint16_t)find_eob(size, scan, coefficients);
  uint8_t entropy_context = (uint8_t)(sign_context << DC_SIGN_CTX_SHIFT);

  buffer.eobs[plane_class] = &eob_value;
  buffer.entropy_ctx[plane_class] = &entropy_context;
  buffer.tcoeff[plane_class] = coefficients;
  macroblock.cb_coef_buff = &buffer;
  macroblock.mbmi_ext_frame = &extended;
  macroblock.e_mbd.mi = &mode_info;
  macroblock.e_mbd.tx_type_map = &tx_type;
  macroblock.e_mbd.tile_ctx = &context;
  mbmi.mode = DC_PRED;
  mbmi.uv_mode = UV_DC_PRED;
  mbmi.ref_frame[0] = INTRA_FRAME;
  eob = eob_value;
  chroma = plane_class;
  skip_symbol = 0;
  emit_event = callback;
  emit_opaque = opaque;
  av1_write_coeffs_txb(&common, &macroblock, &writer, 0, 0, plane_class, 0, tx);
  if (skip_symbol != 1) abort();
  return eob_value;
}

#ifndef AV1_REFERENCE_COEFF_EVENTS_NO_MAIN
static uint32_t random_value = UINT32_C(0x2947fe02);

static uint32_t next_random(void) {
  random_value = UINT32_C(1664525) * random_value + UINT32_C(1013904223);
  return random_value;
}

static void print_event(void *output, int kind, int ctx, int value, int alphabet, int plane_class) {
  fprintf(output, "S %d %d %d %d %d\n", kind, ctx, value, alphabet, plane_class);
}

static void emit_block(int size, const int16_t *scan, tran_low_t *coefficients,
                       int plane, int sign_context, int camera) {
  const int eob_value = find_eob(size, scan, coefficients);
  printf("B %d %d %d %d\n", eob_value, plane, sign_context, camera);
  for (int index = eob_value - 1; index >= 0; --index) {
    const int address = scan[index];
    printf("C %d %d %d %d\n", index, address / size, address % size, coefficients[address]);
  }
  if (av1_reference_coeff_events(size, coefficients, plane, sign_context, print_event, stdout) != eob_value) abort();
  puts("D");
}
static void camera_blocks(FILE *input, int size, const int16_t *scan) {
  enum { QINDEX = 100, CAMERA_BLOCKS = 128 };
  const int dc_step = av1_dc_quant_QTX(QINDEX, 0, AOM_BITS_8);
  const int ac_step = av1_ac_quant_QTX(QINDEX, 0, AOM_BITS_8);
  const int keep = size == 32 ? 20 : 10;
  const int scale = size == 32 ? 2 : 1;
  for (int block = 0; block < CAMERA_BLOCKS; ++block) {
    int32_t transformed[1024];
    tran_low_t levels[1024];
    if (fread(transformed, sizeof(*transformed), size * size, input) != (size_t)(size * size)) abort();
    for (int index = 0; index < size * size; ++index) {
      const int value = transformed[index];
      const int step = index == 0 ? dc_step : ac_step;
      const int level = (abs(value) * scale + step / 2) / step;
      levels[index] = index / size < keep && index % size < keep ? (value < 0 ? -level : level) : 0;
    }
    emit_block(size, scan, levels, size == 32 ? 0 : 1, block % 3, 1);
  }
}

int main(int argc, char **argv) {
  if (argc != 2 && argc != 3) return 1;
  const int size = atoi(argv[1]);
  if (size != 16 && size != 32) return 1;
  av1_rtcd();
  tx = size == 32 ? TX_32X32 : TX_16X16;
  tx_context = get_txsize_entropy_ctx(tx);
  const int16_t *scan = av1_scan_orders[tx][DCT_DCT].scan;
  const int extent = size * size;
  static const int boundaries[] = { 0, 1, 2, 3, 4, 5, 8, 9, 16, 17, 32, 33, 64, 65,
                                    128, 129, 256, 257, 512, 513, 1024 };
  static const int levels[] = { -1048576, -1025, -16, -15, -14, -13, -12, -9, -6, -4, -3,
                                 -2, -1, 1, 2, 3, 4, 5, 6, 8, 9, 12, 13, 14, 15, 16, 1025, 1048575 };
  for (size_t entry = 0; entry < sizeof(boundaries) / sizeof(boundaries[0]); ++entry) {
    const int count = boundaries[entry];
    if (count > extent) break;
    for (int variant = 0; variant < 6; ++variant) {
      tran_low_t coeff[1024] = { 0 };
      for (int index = 0; index < count; ++index) {
        const uint32_t random = next_random();
        if ((random >> 24) % (variant + 1) == 0 || index + 1 == count)
          coeff[scan[index]] = levels[(random >> 8) % (sizeof(levels) / sizeof(levels[0]))];
      }
      emit_block(size, scan, coeff, variant % 2, variant / 2, 0);
    }
  }
  if (argc == 3) {
    FILE *input = fopen(argv[2], "rb");
    if (!input) return 1;
    camera_blocks(input, size, scan);
    fclose(input);
  }
  return 0;
}
#endif
