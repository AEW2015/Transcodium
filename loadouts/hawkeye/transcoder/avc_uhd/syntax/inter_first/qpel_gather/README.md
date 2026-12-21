# Packed reference input for four-lane H.264 luma prediction

`avc_uhd_qpel_luma4_gather` accepts a signed integer sample anchor, the two quarter-pel fractions and a reference handle. It clamps the required 6×9 sample window to the picture edges and fetches aligned 32-byte beats from the selected luma rows. The least-significant response byte is the sample at `fetch_x`. The memory adapter maps the handle and row coordinates to the surface offset and pitch and returns one ordered response per accepted request.

Eight row slots with two adjacent beat slots per row retain overlapping windows. Each lookup checks the complete reference handle, row and beat coordinate. Assert `invalidate_valid` before reusing a handle for a different surface. The gatherer acknowledges invalidation after its active request has retired and its external read has drained. The reset signal also resets the memory bridge so an old response cannot enter a new request. An error retires the current gather request with `window_error` and leaves the failed beat invalid for retry.

The wrapper joins the gatherer to the existing four-lane luma leaf. The replay checks every gathered tap and compares the four predicted samples of each selected original Sony AU3 group with the independent FFmpeg CABAC oracle. The directed cases check all 16 phases, clamping, word crossings, overlapping windows, consecutive cache-hit handshakes, reference handle changes, invalidation and fault retry.

The [simulation receipt](sony-qpel-luma4-gather.json) covers 35 original macroblocks across all five supported P prediction shapes and 15 native quarter-pel phases. Each run matches 8,960 stock predictions from 2,240 groups. The 1,215 aligned reference reads deliver 38,880 bytes. The uncached scalar tap model for the same groups counts 198,080 one-byte reads. The no-gap run takes 4,673 model cycles, and the stalled run takes 8,842. The ready cache sustains 96 consecutive windows in the directed one-group-per-cycle test. An invalidated handle and the retry after a failed read each refill 12 beats.

Use the original fixture, initial access units, AU0 reference and stock oracle described in the [remaining-slice replay](../p_inter_luma4_remaining/README.md).

```sh
python3 test_sony_luma4_gather.py "$work" "$sony_fixture" "$initial_native_access_units" \
  "$au0_i420" "$picture_oracle_work" --ffmpeg "$ffmpeg" --verilator "$verilator"
```
