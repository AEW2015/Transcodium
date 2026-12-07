// SPDX-License-Identifier: 0BSD
#include <stddef.h>
#include <stdint.h>
#include <string.h>

// Returns zero for a malformed stream or insufficient output capacity.
size_t stream_unpack(const uint8_t *source, size_t length, uint8_t *output, size_t capacity)
{
    size_t used = 0;
    const uint8_t *end = source + length;
    while (source < end) {
        const uint8_t *marker = memchr(source, 0xff, (size_t)(end - source));
        size_t literals = (size_t)((marker ? marker : end) - source);
        if (literals > capacity - used)
            return 0;
        memcpy(output + used, source, literals);
        used += literals;
        if (!marker)
            break;
        if (end - marker < 3)
            return 0;
        uint8_t count = marker[1];
        if (!count || count > capacity - used)
            return 0;
        memset(output + used, marker[2], count);
        used += count;
        source = marker + 3;
    }
    return used;
}
