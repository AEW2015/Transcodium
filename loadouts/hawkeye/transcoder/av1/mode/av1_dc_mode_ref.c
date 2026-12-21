#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "av1/common/av1_common_int.h"
#include "av1/common/cfl.h"
#include "av1/common/pred_common.h"
#include "av1/common/reconintra.h"

enum { SPLIT64, NONE32, SKIP_TXFM, Y_DC, UV_DC, FILTER_INTRA };
enum { MI_ROWS = 270, TILE_MI_COLS = 240 };

static void symbol(int kind, int context, int value, int alphabet,
                   aom_cdf_prob *cdf, int adaptive) {
  printf("S %d %d %d %d %d %d\n", kind, context, value, alphabet,
         value ? cdf[value - 1] : CDF_PROB_TOP, cdf[value]);
  if (adaptive) update_cdf(cdf, value, alphabet);
}

static void partition(MACROBLOCKD *xd, int row, int col, BLOCK_SIZE size,
                      PARTITION_TYPE decision, int adaptive) {
  const int half = mi_size_wide[size] / 2;
  if (row + half >= MI_ROWS || col + half >= TILE_MI_COLS) abort();
  const int context = partition_plane_context(xd, row, col, size);
  symbol(size == BLOCK_64X64 ? SPLIT64 : NONE32, context, decision,
         partition_cdf_length(size), xd->tile_ctx->partition_cdf[context],
         adaptive);
}

static void initial_probabilities(FRAME_CONTEXT *fc) {
  for (int context = 12; context < 16; ++context) {
    printf("%d %d ", fc->partition_cdf[context][PARTITION_SPLIT - 1],
           fc->partition_cdf[context][PARTITION_SPLIT]);
  }
  printf("%d %d %d %d %d\n", fc->partition_cdf[8][PARTITION_NONE],
         fc->skip_txfm_cdfs[0][0], fc->kf_y_cdf[0][0][DC_PRED],
         fc->uv_mode_cdf[CFL_ALLOWED][DC_PRED][UV_DC_PRED],
         fc->filter_intra_cdfs[BLOCK_32X32][0]);
}

int main(int argc, char **argv) {
  FRAME_CONTEXT fc = { 0 };
  av1_init_mode_probs(&fc);
  if (argc == 2 && !strcmp(argv[1], "--seeds")) {
    initial_probabilities(&fc);
    return 0;
  }
  if (argc != 1 && (argc != 2 || strcmp(argv[1], "--frozen"))) return 2;
  const int adaptive = argc == 1;
  AV1_COMMON cm = { 0 };
  SequenceHeader sequence = { 0 };
  sequence.enable_filter_intra = 1;
  cm.seq_params = &sequence;
  PARTITION_CONTEXT above[TILE_MI_COLS] = { 0 };
  MACROBLOCKD xd = { 0 };
  xd.tile_ctx = &fc;
  xd.above_partition_context = above;
  MB_MODE_INFO block = { 0 };
  block.bsize = BLOCK_32X32;
  block.mode = DC_PRED;
  block.uv_mode = UV_DC_PRED;
  MB_MODE_INFO *mi = &block;
  xd.mi = &mi;
  for (int sb_row = 0; sb_row < MI_ROWS; sb_row += mi_size_wide[BLOCK_64X64]) {
    memset(xd.left_partition_context, 0, sizeof(xd.left_partition_context));
    for (int sb_col = 0; sb_col < TILE_MI_COLS; sb_col += mi_size_wide[BLOCK_64X64]) {
      const int step = mi_size_wide[BLOCK_32X32];
      for (int dy = 0; dy < 2; ++dy) {
        for (int dx = 0; dx < 2; ++dx) {
          const int row = sb_row + step * dy;
          const int col = sb_col + step * dx;
          printf("B %d %d\n", row / step, col / step);
          if (!dy && !dx)
            partition(&xd, row, col, BLOCK_64X64, PARTITION_SPLIT, adaptive);
          partition(&xd, row, col, block.bsize, PARTITION_NONE, adaptive);
          xd.above_mbmi = row ? &block : NULL;
          xd.left_mbmi = col ? &block : NULL;
          const int skip_context = av1_get_skip_txfm_context(&xd);
          symbol(SKIP_TXFM, skip_context, block.skip_txfm, 2,
                 fc.skip_txfm_cdfs[skip_context], adaptive);
          symbol(Y_DC, 0, block.mode, INTRA_MODES,
                 get_y_mode_cdf(&fc, xd.above_mbmi, xd.left_mbmi), adaptive);
          const CFL_ALLOWED_TYPE cfl = is_cfl_allowed(&xd);
          symbol(UV_DC, cfl, block.uv_mode, UV_INTRA_MODES - !cfl,
                 fc.uv_mode_cdf[cfl][block.mode], adaptive);
          if (!av1_filter_intra_allowed(&cm, &block)) abort();
          symbol(FILTER_INTRA, 0, block.filter_intra_mode_info.use_filter_intra,
                 2, fc.filter_intra_cdfs[block.bsize], adaptive);
          update_partition_context(&xd, row, col, block.bsize, block.bsize);
        }
      }
    }
  }
  return 0;
}
