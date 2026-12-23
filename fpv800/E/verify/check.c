// Reference integrity monitor, little-endian 128-bit beats.
#include <stdint.h>
#include <stddef.h>
#include <string.h>
void check128(const uint8_t *src, size_t count, uint8_t *out) {
    uint64_t lo=0,hi=0;
    for (size_t i=0;i<count;i++) {
        uint64_t x,y;
        memcpy(&x,src+i*16,8);
        memcpy(&y,src+i*16+8,8);
        const uint64_t carry=hi>>63;
        hi=(hi<<1)^(lo>>63)^y;
        lo=(lo<<1)^x^(carry?0x87:0);
    }
    memcpy(out,&lo,8);
    memcpy(out+8,&hi,8);
}
