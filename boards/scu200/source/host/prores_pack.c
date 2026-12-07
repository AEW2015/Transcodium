#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum { stripe_bytes = 32, input_capacity = 4 * 1024 * 1024 };

static void store_length(uint8_t *destination, uint32_t length)
{
    for (unsigned byte = 0; byte < sizeof(length); ++byte)
        destination[byte] = (uint8_t)(length >> (8 * byte));
}

/* Convert two consecutive aligned pictures to the weighted SCU200 pair
 * format. The caller supplies a separate output buffer. Return its used bytes. */
size_t scu200_pack_prores_pair(uint8_t *destination, size_t capacity,
                             const uint8_t *source, size_t size,
                             uint32_t first, uint32_t second)
{
    if (first < 8 || second < 8 || first > input_capacity || second > input_capacity)
        return 0;

    const size_t first_span = (first + stripe_bytes - 1) & ~(size_t)(stripe_bytes - 1);
    const size_t second_span = (second + stripe_bytes - 1) & ~(size_t)(stripe_bytes - 1);
    const size_t packed_size = stripe_bytes + first_span + second_span;
    if (size != first_span + second || packed_size > capacity || packed_size > input_capacity)
        return 0;

    memset(destination, 0, stripe_bytes);
    memcpy(destination, "pair", 4);
    store_length(destination + 4, first);
    store_length(destination + 8, second);
    destination[12] = 1;

    const uint8_t *picture[2] = { source, source + first_span };
    size_t remaining[2] = { first, second };
    const int32_t first_stripes = (int32_t)(first_span / stripe_bytes);
    const int32_t second_stripes = (int32_t)(second_span / stripe_bytes);
    int32_t progress = 0;
    destination += stripe_bytes;
    while (remaining[0] || remaining[1]) {
        const unsigned stream = !remaining[0] || (progress > 0 && remaining[1]);
        const size_t bytes = remaining[stream] > stripe_bytes ? stripe_bytes : remaining[stream];
        if (bytes == stripe_bytes) {
            memcpy(destination, picture[stream], stripe_bytes);
        } else {
            memset(destination, 0, stripe_bytes);
            memcpy(destination, picture[stream], bytes);
        }
        destination += stripe_bytes;
        picture[stream] += bytes;
        remaining[stream] -= bytes;
        progress += stream ? -first_stripes : second_stripes;
    }
    return packed_size;
}
