// Produce directed reference vectors using libaom's DCT_DCT context functions.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "av1/common/scan.h"
#include "av1/common/txb_common.h"

int main(int argc, char **argv) {
  const int size = argc == 2 ? atoi(argv[1]) : 0;
  if (size != 16 && size != 32) return 1;
  const TX_SIZE tx = size == 32 ? TX_32X32 : TX_16X16;
  const int bhl = get_txb_bhl(tx);
  const int stride = size + TX_PAD_HOR;
  const int16_t *order = av1_scan_orders[tx][DCT_DCT].scan;
  static const int dx[] = { 1, 0, 1, 2, 0 };
  static const int dy[] = { 0, 1, 1, 0, 2 };
  static const int magnitudes[] = { 0, 1, 2, 3, 5, 6, 9, 12, 13, 14, 15, 16, 65535, 1048576 };
  uint32_t random = 0x83949811u;
  for (int index = 0; index < size * size; ++index) {
    const int pos = order[index];
    const int x = pos % size;
    const int y = pos / size;
    for (int sample = 0; sample < 16; ++sample) {
      uint8_t buffer[TX_PAD_2D] = { 0 };
      uint8_t *levels = set_levels(buffer, size);
      int neighbors[5];
      for (int n = 0; n < 5; ++n) {
        random = random * 1664525u + 1013904223u;
        const int raw = (int)(random >> 24);
        const int value = sample < 8 ? raw % (sample + 1) : raw;
        neighbors[n] = AOMMIN(value, 15);
        // The highest scan position has no nonzero successors in its context.
        if (!(sample & 1) && x + dx[n] < size && y + dy[n] < size)
          levels[(y + dy[n]) * stride + x + dx[n]] = (uint8_t)value;
        if (sample & 1) neighbors[n] = 0;
      }
      const int at_eob = sample & 1;
      const int magnitude = magnitudes[(sample + index) % (sizeof(magnitudes) / sizeof(*magnitudes))];
      if (at_eob && magnitude == 0) continue;
      const int base = get_lower_levels_ctx_general(at_eob, index, bhl, size, levels, pos, tx, TX_CLASS_2D);
      const int range = get_br_ctx(levels, pos, bhl, TX_CLASS_2D);
      const int base_symbol = AOMMIN(magnitude, NUM_BASE_LEVELS + 1) - at_eob;
      const int has_range = magnitude > NUM_BASE_LEVELS;
      const int remainder = AOMMIN(AOMMAX(0, magnitude - 1 - NUM_BASE_LEVELS), COEFF_BASE_RANGE);
      const int has_golomb = magnitude > COEFF_BASE_RANGE + NUM_BASE_LEVELS;
      const int golomb = has_golomb ? magnitude - COEFF_BASE_RANGE - 1 - NUM_BASE_LEVELS : 0;
      printf("%d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d\n", x, y, index, at_eob, magnitude,
             neighbors[0], neighbors[1], neighbors[2], neighbors[3], neighbors[4],
             base, range, base_symbol, has_range, remainder, has_golomb, golomb);
    }
  }
  return 0;
}
