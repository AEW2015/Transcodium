# ProRes component coefficient decoder

The Agilex 5 board uses this decoder for the variable-length coefficients of one progressive ProRes slice component. The surrounding decoder supplies the parsed payload and performs inverse quantization, inverse transform, scan mapping and picture assembly. [Deployed SystemVerilog source](../../boards/agilex5/quartus/design/codec/prores_coefficients.sv) · [SMPTE RDD 36:2022, §7.1](https://pub.smpte.org/pub/rdd36/rdd36-2022.pdf)

## Streaming contract

- Submit a component on `start_valid && start_ready`. The supported `log2_blocks` values are 1 through 5 (2–32 blocks). Supply 1–4 valid bytes at the high end of each accepted 32-bit word, first bit in bit 31. Assert `in_last` on its final word.
- Each accepted `coeff_valid` event carries a sparse scan index and signed 16-bit value. The decoder emits all DC values, including zero, followed by nonzero AC values.
- The consumer can apply backpressure with `coeff_ready` and `done_ready`. Coefficients are provisional until the terminal handshake. Status 0 accepts the component. Status 1 rejects the block count, 2 the word byte count, 3 a malformed or truncated code, and 4 an out-of-range value or scan position. On error discard the component and stop supplying its remaining payload. Synchronous reset aborts a component.

## Run the regression

Run from the repository root with Python 3, Verilator 5, Make and a C++17 compiler. The test generates its input and builds the board decoder in a temporary directory.

```sh
python3 codecs/prores/tests/verify_coefficients.py
```

The Python encoder starts with known DC and sparse AC values. The C++ harness compares each coefficient and scan index against those input values, and checks the terminal status. It replays 75 deterministic cases with continuous handshakes, then with variable input word lengths and randomized stalls. Each mode expects 4,654 coefficient events. Cases exercise adaptive Rice and exponential codes, both signs, the final legal slot, overflows, malformed padding and reset while a coefficient is held.
