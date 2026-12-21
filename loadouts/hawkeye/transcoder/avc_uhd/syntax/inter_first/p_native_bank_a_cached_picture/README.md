# Cached Bank A replay of the native Sony P picture

The cached packed predictor joins the [64-line Bank A reference cache](../p_native_bank_a_cache/README.md) to the exact phase-selective predictor used by the [sparse native P reconstruction worker](../p_native_packed_sparse_residual/README.md). The wrapper accepts a fenced planar 3840×2160 I420 descriptor with its Bank A base, reference handle, and generation. It translates every aligned reference request to a one-beat 32-byte read. The sparse worker receives the original four-sample prediction stream and combines it with the live native residuals.

The reference descriptor becomes active after the predictor and cache have drained. A change invalidates the packed predictor's window tags and the Bank A cache tags. Reannouncing the same descriptor retains both. A start carrying a stale handle or generation returns one terminal error before any pixel or Bank A read. An error response from Bank A reaches the native predictor through its ordinary return handshake. The predictor drains its accepted reads before retiring the failed prediction.

The full native replay keeps the same reference descriptor across all eight slices of original Sony AU3. It checks every prediction and reconstructed sample against the original stock vectors, verifies every retained reference beat against the accepted native AU0 I420 capture, and compares the native CABAC start and positive terminate checkpoints to the prior sparse replay. The serial replay includes independent stalls on Bank A command acceptance and delayed read responses. The parallel 125 MHz Bank A estimate remains in the [shared cache replay](../p_native_bank_a_cache/sony-native-p-bank-a-cache.json).

| Memory schedule | Logical reference beats | Bank A reads | Cached serial cycles | Uncached serial cycles |
| --- | ---: | ---: | ---: | ---: |
| Ordered refills, three-cycle gaps | 1,708,745 | 1,104,786 | 26,141,004 | 28,580,591 |
| Ready, zero gaps | 1,708,745 | 1,105,045 | 14,220,497 | 14,220,409 |

Both runs match 12,441,600 stock I420 samples and all 32,400 macroblocks. The ordered run offers new Bank A commands on five of seven cycles and returns accepted reads after 9–13 cycles in order. That timing pattern restarts per macroblock. The cache saves 2,439,587 serial cycles in the ordered run. Its longest slice takes 3,602,022 cycles. [Full native cached picture receipt](sony-native-p-cached-picture.json)

The directed port replay holds a replacement generation pending while the predictor finishes a block. It rejects a stale start at the original handle and base. An errored physical read returns with three more Bank A reads pending. The predictor drains all three, emits one terminal error, then reconstructs the retry exactly. [Generation and failure replay receipt](sony-native-p-cached-predictor-ports.json)

## Reproduce

Prepare the original Sony fixture, source prefix, header trace, stock oracle, and pinned packed predictor files as described in the [sparse native replay](../p_native_packed_sparse_residual/README.md). Generate the original AU0 image and its proof with the [native I picture replay](../../native_picture/README.md). Use a new private output directory per command.

```sh
python3 replay_sony_p_cached_picture.py "$PICTURE_WORK" "$SONY_FIXTURE" "$HEADERS" \
  "$NATIVE_PREFIX" "$AU0_I420" "$AU0_RTL_PROOF" "$PICTURE_ORACLE_WORK" \
  --predictor-sources "$PREDICTOR_8249313" --ffmpeg "$FFMPEG" --verilator "$VERILATOR"
python3 test_cached_predictor_ports.py "$DIRECTED_WORK" \
  --predictor-sources "$PREDICTOR_8249313" --verilator "$VERILATOR"
```
