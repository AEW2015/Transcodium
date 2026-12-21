# Bank A stripe prefetch service plan

The two tiles visit 32×32 leaves in 64×64 superblock order. While either tile traverses a superblock row, its top and bottom leaves both need source data. Keep two adjacent 32-luma-row swaths available as one active stripe. Prefetch the next pair into the other bank while both tiles consume the current stripe. This also keeps the Cb and Cr samples of each UV row in one local native line.

| Storage unit | Visible Y / UV rows | Bytes | 256-bit lines |
| --- | ---: | ---: | ---: |
| One full-width swath | 32 / 16 | 92,160 | 2,880 |
| One full-width superblock stripe | 64 / 32 | 184,320 | 5,760 |
| One active and one fill stripe | 128 / 64 | 368,640 | 11,520 |
| Final partial stripe | 56 / 28 | 161,280 | 5,040 |

The two sets contain 2,949,120 logical bits, an ideal capacity floor of 144 M20Ks. Split each stripe by tile, giving four physical stores with 2,880 native lines each. Eight 32-bit-wide banks per store at a depth of 2,880 could use 192 M20Ks if each bank maps in six 512-row blocks. The exact count depends on the memory geometry Quartus chooses. The split allows the decoder's prefetch fill to target the inactive sets while each tile reads its active data independently.

Use the `{slot, lease, source_y, source_uv, pitch}` descriptor and the existing Bank A requester path. Issue aligned sequential addresses from both planes with up to 16 outstanding requests and track the destination stripe, tile and native word for each ordered response. The existing `prores_hd_axi_reader` uses a window of up to 16 outstanding native reads and a combined reservation for outstanding and buffered data. Keep source and H2C requester accounting independent. [Existing P1 prefetch source](../../../../quartus/prores-av1-1080p-native-duplex/codec-rtl/prores_hd_axi_reader.sv)

The source scheduler can carry its already-computed plane, row, tile-relative line and 64-bit word selection to the stripe lookup. This keeps the local RAM index independent of the 1,920-byte external row stride. Mark a stripe ready after every planned Y and UV native response commits. Swap it into service after both tile readers retire the current stripe and after the next stripe is ready. For the partial bottom stripe, fetch visible lines and repeat each plane's final visible row on requests for padded samples. Keep the frame lease through both readers and the final accepted packet byte.

At 125 MHz, the 32 fps service budget is 3,906,250 cycles. The independent-port reference used up to 3,701,161 cycles and left 205,089 cycles of margin. The two-outstanding demand adapter with UV reuse uses the minimum 97,200 visible native reads, but the first actual packet still took 5,676,856 cycles at a 38–42-cycle return. At a mean 40-cycle return, an ideal continuously utilized 16-request window averages 2.5 cycles per line, or about 14,400 cycles per full stripe. The arithmetic assumes adequate AR and R service. Overlap fill with consumption because a fully serialized 97,200-line fill at that rate would already cost 243,000 cycles.

The next model needs six byte-exact complete packets with 97,200 visible reads per frame, no stale or in-use stripe overwrite, bounded response ownership through stalls and fault drain, and worst start-to-surface-fence time within the 32 fps cycle budget. Measure startup fill and stripe-swap bubbles separately before estimating board throughput or arranging a combined fit. [Demand adapter diagnostic](../bank_a_issue_packet/camera-bank-a-issue-packet-result.json) · [Independent-port packet result](../camera_packet/camera-buffered-packet-result.json)
