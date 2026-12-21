#ifndef HAWKEYE_AV1_COEFF_EVENTS_REF_H
#define HAWKEYE_AV1_COEFF_EVENTS_REF_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef void (*Av1ReferenceCoeffEventCallback)(void *opaque, int kind, int context,
                                               int value, int alphabet, int chroma);

// Returns EOB, or -1 for invalid arguments. The libaom hook is single-threaded.
int av1_reference_coeff_events(int size, int32_t *coeffs_in_aom_order, int chroma,
                               int dc_sign_context, Av1ReferenceCoeffEventCallback callback,
                               void *opaque);

#ifdef __cplusplus
}
#endif

#endif
