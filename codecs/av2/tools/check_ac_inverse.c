/* Golden 8-bit DC predictor and DCT_DCT pixels from unmodified AVM v1.0.0.
 * stdin rows are top and left sums (-1 if absent), then 36 signed levels.
 * stdout has one byte of prediction and 256 raster bytes per block. */
#include <stdio.h>
#include "config/avm_dsp_rtcd.h"
#include "av2/common/idct.h"
#include "av2/common/quant_common.h"
#include "av2/common/scan.h"

static void fill(uint16_t *edge, int sum) {
    for (int i = 0; i < 16; ++i) {
        edge[i] = sum <= 0 ? 0 : sum > 255 ? 255 : sum;
        sum -= edge[i];
    }
}

int main(void) {
    const int qdc = av2_dc_quant_QTX(80, 0, 0, AVM_BITS_8);
    const int qac = av2_ac_quant_QTX(80, 0, 0, AVM_BITS_8);
    const int16_t *scan = av2_scan_orders[TX_16X16][DCT_DCT].scan;
    if (qdc != 392 || qac != 392 || av2_get_tx_scale(TX_16X16)) return 1;
    int top, left;
    while (scanf("%d%d", &top, &left) == 2) {
        uint16_t a[16], b[16], dst[256];
        fill(a,top);
        fill(b,left);
        if (top >= 0 && left >= 0) avm_highbd_dc_predictor_16x16_c(dst,16,a,b,8);
        else if (top >= 0) avm_highbd_dc_top_predictor_16x16_c(dst,16,a,b,8);
        else if (left >= 0) avm_highbd_dc_left_predictor_16x16_c(dst,16,a,b,8);
        else avm_highbd_dc_128_predictor_16x16_c(dst,16,a,b,8);
        putchar(dst[0]);
        TxfmParam p = {0};
        p.tx_size = TX_16X16;
        p.tx_type = DCT_DCT;
        p.bd = 8;
        tran_low_t coeff[256] = {0};
        for (int i = 0; i < 36; ++i) {
            int level;
            if (scanf("%d", &level) != 1) return 2;
            if (!level) continue;
            p.eob = i+1;
            int sign = level < 0 ? -1 : 1;
            coeff[scan[i]] = sign*ROUND_POWER_OF_TWO(sign*level*(i ? qac : qdc), QUANT_TABLE_BITS);
        }
        if (p.eob) inv_txfm_c(coeff,dst,16,&p);
        for (int i = 0; i < 256; ++i) putchar(dst[i]);
    }
    return ferror(stdin) || ferror(stdout);
}
