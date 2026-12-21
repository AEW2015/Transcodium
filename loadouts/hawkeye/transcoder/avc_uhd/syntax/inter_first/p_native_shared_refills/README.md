# Native Sony P contention on a shared Bank A port

An observation-only SystemVerilog bind records the actual reference handshakes and accepted reconstruction chunks from all eight original Sony AU3 slices. Each capture reproduces the [sparse native decoder](../p_native_packed_sparse_residual/README.md) cycle counts and CABAC terminators and matches all 12,441,600 decoded I420 bytes against FFmpeg. The C++ model parses the typed records directly and reproduces all eight isolated slice times exactly before replaying concurrent lanes. [Capture manifest](capture-manifest.json) · [Shared port replay](sony-native-p-shared-bank-a.json)

| Modeled work | Zero-gap capture | Three-cycle-gap capture | Ordered-refill capture |
| --- | ---: | ---: | ---: |
| Eight independent memory ports | 2,099,287 | 3,215,590 | 3,889,594 |
| Eight decoders, one shared port | 2,342,902 | 3,321,205 | 3,993,159 |
| Shared decoders and native writer | 2,548,120 | 3,424,154 | 4,101,569 |
| Writer and overlapped previous-frame scaler | 2,825,581 | 3,484,434 | 4,134,309 |
| Overlap with scaled-surface writes | 2,900,988 | 3,523,364 | 4,157,688 |
| Same overlap, five of seven command cycles available | 3,300,444 | 3,805,130 | 4,324,881 |
| Decode, native write fence, then scale the same frame | 4,686,497 | 5,562,531 | 6,239,946 |

The 125 MHz budget is 3,906,250 cycles at 32 fps. Under the ordered-refill capture, sharing Bank A puts the eight decoders at 31.30 modeled fps. The modeled writer and overlapped previous-frame scaler reduce the rate to 30.23 fps, and storing the scaled surface reduces it to 30.06 fps. With a five-of-seven-cycle command limit, that case reaches 28.90 fps. The same-frame fenced scaler case takes 6,239,946 model cycles from native decode through the last scaler read.

| Ordered-refill change | Additional model cycles | Cumulative cycles over the 32 Hz budget |
| --- | ---: | ---: |
| Eight decoders share Bank A | 103,565 | 86,909 |
| Add native surface writes and chunk intake | 108,410 | 195,319 |
| Overlap a previously fenced scaler read | 32,740 | 228,059 |
| Write the scaled surface | 23,379 | 251,438 |
| Limit new commands to five of seven cycles | 167,193 | 418,631 |

The decoder reads 54,679,840 bytes, the native writer and scaler read each move 12,441,600 bytes, and the optional scaled surface adds 3,110,400 write bytes. The fully materialized model transfers 82,673,440 bytes per picture. Each decoder preserves the captured offer delays and per-beat return lags while arbitrating a shared round-robin command port and a shared payload slot. The replay models one 32-byte read return or write payload per cycle. It uses two 92,160-byte bands per decoder lane, one for intake and one for flush. This local buffering assumption requires 1,474,560 bytes across the eight lanes. The writer limits outstanding responses to eight and the modeled scaler uses the verified 48,600 eight-beat bursts paced from the observed isolated average. DRAM address mapping, refresh, actual arbitration across board clock domains, final scaler datapath drain and encoding remain outside these timing figures. [Native surface store receipt](../../../surface/sony-i420-store.json) · [Fenced scaler receipt](../../../surface/sony-i420-scale.json)

Use the original source fixtures and predictor snapshot from the [sparse residual replay](../p_native_packed_sparse_residual/README.md). The capture generates three private handshake files. The test builds and runs one model at a time.

```sh
python3 capture_native_refills.py "$capture_work" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" "$picture_oracle_work" \
  --predictor-sources "$predictor_8249313" --ffmpeg "$ffmpeg" --verilator "$verilator"
python3 run_shared_bank_a.py "$capture_work/capture-manifest.json" "$model_work"
```

## AXI read arbiter

The separate arbiter uses the common 33-bit address, eight-bit burst length, seven-bit ID and 256-bit read data signals. A buffered round-robin selector maps each client's local ID zero onto its own Bank A ID and limits each client to four reserved reads. Native one-beat commands and scaler bursts use the same interface. Read beats may interleave across client IDs and retain AXI ordering within an ID. The downstream read channel assigns IDs zero through eight with the default nine clients.

The [directed RTL test](sony-bank-a-read-arbiter.json) checks stable blocked AR, per-client credit limits, interleaved R, client-specific R stalls, ordinary and errored returns, and rejection of unsolicited IDs. It is separate from the shared-port timing model and the writer's AW, W and B path.

```sh
python3 test_bank_a_arbiter.py "$arbiter_work" --verilator "$verilator"
```
