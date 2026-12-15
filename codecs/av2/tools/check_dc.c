/* Exercise stock AVM's quantizer and full matrix inverse for every DC level
 * this encoder can emit. Return each result to the Python test as text. */
#include <stdio.h>
#include "av2/common/idct.h"
#include "av2/common/quant_common.h"

int main(void) {
    const int step = av2_dc_quant_QTX(80, 0, 0, AVM_BITS_8);
    if (step != 392) return 1;
    for (int chroma = 0; chroma < 2; ++chroma) {
        const int side = chroma ? 8 : 16;
        const int limit = chroma ? 333 : 666;
        TxfmParam p = {0};
        p.tx_size = chroma ? TX_8X8 : TX_16X16;
        p.tx_type = DCT_DCT;
        p.bd = 8;
        p.eob = 1;
        if (av2_get_tx_scale(p.tx_size)) return 2;
        for (int level = -limit; level <= limit; ++level) {
            const int sign = (level < 0) ? -1 : 1;
            const int prediction = level < 0 ? 255 : 0;
            tran_low_t coeff[256] = {0};
            uint16_t pixels[256];
            for (int i = 0; i < side * side; ++i) pixels[i] = prediction;
            coeff[0] = sign * ROUND_POWER_OF_TWO(sign * level * step, QUANT_TABLE_BITS);
            inv_txfm_c(coeff, pixels, side, &p);
            for (int i = 1; i < side * side; ++i)
                if (pixels[i] != pixels[0]) return 3;
            printf("%d %d %d\n", chroma, level, pixels[0] - prediction);
        }
    }
    return 0;
}
