# Bank A reference cache for native Sony P slices

The replay uses all eight captured Sony AU3 slice streams. Each stream comes from the sparse native RTL decoder that matched all 12,441,600 AU3 I420 bytes against FFmpeg. The read cache supplies repeated aligned 32-byte beats from the accepted native AU0 RTL surface. The model checks every cache hit against that surface and retains every captured logical reference request, native writer transfer, scaler read, and scaled-surface write. [Captured original traffic](../p_native_shared_refills/capture-manifest.json) · [AU0 RTL capture recipe](../../native_picture/README.md)

The ordered-refill profile with five of seven command cycles available gave these results at a modeled 125 MHz. The 32 fps budget is 3,906,250 cycles.

| Per-lane configuration | Bank A reference beats | All work cycles | Modeled fps |
| --- | ---: | ---: | ---: |
| Four credits, no cache | 1,708,745 | 4,324,881 | 28.90 |
| Eight credits, no cache | 1,708,745 | 4,315,263 | 28.97 |
| 32 cache lines, four credits | 1,406,160 | 3,988,587 | 31.34 |
| 64 cache lines, four credits | 1,104,782 | 3,668,011 | 34.08 |
| 128 cache lines, four credits | 788,080 | 3,334,241 | 37.49 |
| 256 cache lines, four credits | 650,253 | 3,190,052 | 39.18 |

The 64-line cache removes 603,963 Bank A read beats or 19,326,816 bytes and leaves 238,239 model cycles below the 32 fps budget. It is the smallest measured configuration to clear the budget on all three captured profiles. The model has a cold cache per lane, direct-mapped tags, one-cycle local hits, and fills on Bank A data return. Same-lane beats retire in order. Bank A misses retain the captured offer delays and response lags. The inherited scheduler models a single shared payload slot and overlaps the previous frame's scaling. [Reference cache replay receipt](sony-native-p-bank-a-cache.json) · [Baseline Bank A model and assumptions](../p_native_shared_refills/README.md)

The 64-line RTL cache accepts one aligned request per cycle when one of its four ordered slots is free. A bank response can enter its reserved slot independently of lane output backpressure. The cache retains beats when the current reference generation is reannounced. A new generation takes effect after outstanding reads and responses have drained, whereupon it invalidates the previous tags. The reference generation must represent the immutable contents of the referenced surface. The upstream address is a 33-bit absolute Bank A byte address. The cache's bank-side request is a fixed one-beat 32-byte read for the lane's existing AXI ID.

The RTL declares 16,384 cache-data bits per lane and 131,072 across eight lanes, plus 1,408 tag bits, 64 valid flags, and four transient response slots per lane. Its dual-port data array carries the Quartus M20K inference attribute. Quartus block packing, ALM count, and timing require synthesis and fit. The native wire replay checks cache data and request ordering in one instance across the eight original slices. The throughput table comes from the independent eight-lane shared Bank A simulation.

Both RTL schedules returned all 1,708,745 native reference beats and matched 54,679,840 bytes against AU0. The ready schedule served 603,959 beats locally. With independent bank and lane response stalls it served 603,954 beats locally and exercised all four reserved slots. The directed cases cover a generation change at the same address, an unchanged generation across idle, bad alignment, and a Bank A error response. [Native cache RTL replay receipt](sony-native-p-bank-a-cache-rtl.json)

## Reproduce

Generate the native traffic with [capture_native_refills.py](../p_native_shared_refills/capture_native_refills.py). Generate the accepted AU0 I420 image and its proof with the [native AU0 capture replay](../../native_picture/README.md). Run the model and RTL replay with new output directories.

```sh
python3 run_reference_cache.py "$CAPTURE_MANIFEST" "$AU0_I420" "$AU0_PROOF" "$MODEL_WORK"
python3 test_reference_cache.py "$CAPTURE_MANIFEST" "$AU0_I420" "$AU0_PROOF" "$RTL_WORK" \
  --verilator "$VERILATOR"
```
