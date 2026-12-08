# Bank A stripe fill and serve

`av1_camera_stripe_reader.sv` accepts a slot, lease, stripe index, destination bank and separate aligned Y and UV bases. It issues contiguous single-beat 256-bit reads under requester ID 2 with up to 16 outstanding. Ordered replies supply their plane, row and column to the destination memory. The reader reports the command tag after all valid replies commit. A malformed reply stops further offers and drains already accepted requests through their terminal beats.

`av1_camera_stripe_buffer.sv` stores two adjacent 32-row swaths in each bank, split into left and right tile memories. The two banks hold 368,640 bytes of source data. A fill becomes visible after successful tagged completion. A serve request matches the resident slot, lease and stripe. The other bank can fill while both tile ports serve the current stripe. The final partial stripe reads 56 visible Y rows and 28 visible UV rows. Local lookups clamp padded requests to the final visible row. Finish stops new word requests, waits for both responses to retire, and preserves the released tag until it is acknowledged.

The directed run checked 5,760 native lines for a full stripe and 5,040 for the final partial stripe. It matched 46,080 returned 64-bit words, including 23,038 while the other bank filled. The full fill took 15,879 modeled cycles and the partial fill took 13,898 at the same 38–42-cycle return profile used in the Bank A packet replay. It reached 16 native reads outstanding and drained a malformed-response case through 20 accepted native reads. A stale lease and an out-of-range stripe descriptor were rejected. [Directed verification receipt](camera-stripe-buffer-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/stripe_prefetch/test_av1_camera_stripe_buffer.py \
  "$STRIPE_RUN" --verilator "$VERILATOR"
```
