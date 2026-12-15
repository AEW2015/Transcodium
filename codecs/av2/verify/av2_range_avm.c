// Independent oracle for arithmetic partitions, linked against stock AVM.
// Feed generated test data on stdin. No AVM internals are modified.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "avm_dsp/entdec.h"
#include "avm_dsp/entenc.h"
#include "config/avm_dsp_rtcd.h"

int main(void) {
    uint32_t size, tokens, count = 0;
    int rc;
    while ((rc = scanf("%" SCNu32 " %" SCNu32, &size, &tokens)) == 2) {
        if (!size || !tokens || size > 16777216) return 2;
        unsigned char *payload = malloc(size);
        if (!payload) return 2;
        for (uint32_t i = 0; i < size; ++i)
            if (scanf("%2hhx", &payload[i]) != 1) return 2;
        od_ec_dec reader;
        od_ec_enc writer;
        avm_od_ec_dec_init(&reader, payload, size);
        avm_od_ec_enc_init(&writer, size);
        for (uint32_t i = 0; i < tokens; ++i) {
            int s, n, decoded;
            if (scanf("%d %d", &s, &n) != 2) return 2;
            if (n == 0) {
                if (s != 0 && s != 1) return 2;
                decoded = od_ec_decode_bool_bypass(&reader);
                od_ec_encode_bool_bypass(&writer, s);
            } else {
                if (n < 2 || n > 8 || s < 0 || s >= n) return 2;
                uint16_t icdf[8] = {0};
                for (int j = 0; j < n - 1; ++j) {
                    int edge;
                    if (scanf("%d", &edge) != 1 || edge < 1 || edge > 32767)
                        return 2;
                    icdf[j] = 32768 - edge;
                }
                decoded = avm_od_ec_decode_cdf_q15_c(&reader, icdf, n);
                avm_od_ec_encode_cdf_q15(&writer, s, icdf, n);
            }
            if (decoded != s) {
                fprintf(stderr, "partition %u token %u expected %d decoded %d\n",
                        count, i, s, decoded);
                return 1;
            }
        }
        uint32_t written;
        const unsigned char *ref = avm_od_ec_enc_done(&writer, &written);
        if (!ref || written != size || memcmp(ref, payload, size)) {
            fprintf(stderr, "partition %u differs from AVM encoder\n", count);
            return 1;
        }
        avm_od_ec_enc_clear(&writer);
        free(payload);
        ++count;
    }
    if (rc != EOF || !count) return 2;
    printf("AV2_RANGE_AVM_PASS partitions=%u\n", count);
    return 0;
}
