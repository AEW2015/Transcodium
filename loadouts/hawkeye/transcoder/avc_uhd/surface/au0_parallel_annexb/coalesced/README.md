# Sony AU0 packed tail records

This opt-in admission overlay coalesces consecutive RBSP tail bytes from one slice into an existing 32-bit spool record. A five-byte staging register retains up to two bytes after a three-byte pop and admits up to three new bytes on the same clock. A stalled record stays stable. The current slice owns the packer through acceptance of the final record, including an empty terminal record when the byte count requires one. A malformed input fragment closes the packer with an error, and the scanner consumes the rest of the access unit before rejection. The original PPS parser, spool write fence, lane response validation and retirement drain remain in the admission path.

| Standalone adapter measurement | Original records | Packed triplets |
| --- | ---: | ---: |
| Spool words per complete AU | 2,218,936 | 742,475 |
| Spool bytes per complete AU | 8,875,744 | 2,969,900 |
| Fenced admission, ready memory | 2,230,509 cycles | 2,230,509 cycles |
| Fenced admission, independent stalls | 2,602,518 cycles | 2,443,021 cycles |
| Eight-lane feed, ready memory | 843,673 cycles | 282,247 cycles |
| Eight-lane feed, independent stalls | 3,851,401 cycles | 1,288,465 cycles |

All eight slice prefixes, PPS settings, exact CABAC start offsets, 2,227,538 tail-and-prefix bytes and terminal flags matched the same original AU0 scoreboard. The error replay yielded one terminal error for the affected lane and drained five pending peer returns before reusing the slot. The original 4,096-byte truncation drained and rejected before dispatch. [Replay receipt](sony-au0-coalesced-admission.json)

The spool uses 66.54% fewer logical words. The original size bound gives up to 742,665 words per slot, including each slice's rounded tail and terminal. Two slots have a combined capacity of 5,941,320 bytes. At 30 pictures/s, the exact observed per-picture size implies 89.10 MB/s spool reads and 89.10 MB/s spool writes. Together with resident Annex B reads and I420 writes, that is about 618.28 MB/s of logical traffic before burst overhead. Integrated shared DDR must still validate packed transactions, read arbitration under simultaneous writer traffic and reader starvation. Admission and lane-feed cycles above come from the independent memory model. The [original decode and publication proof](../../au0_parallel_picture/sony-au0-parallel-ping-pong-retained-grant.json) remains the separate picture-service baseline.

Run with the original [serial stage and replay fixtures](../README.md).

```sh
python3 replay_coalesced_admission.py \
  --serial-stage /path/to/live-lint-verified \
  --annexb /path/to/au0.h264 \
  --vectors /path/to/private-picture-vectors.txt \
  --verilator /path/to/verilator \
  --work /path/to/new/output
```
