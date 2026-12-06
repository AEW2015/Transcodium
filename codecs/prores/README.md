# ProRes component coefficient decoder

[prores_coefficients.sv](rtl/prores_coefficients.sv) decodes the variable-length coefficient stream for one component of a progressive ProRes slice. The Agilex 5 prototype used this kernel on 10-bit ProRes 422 Standard input. Its ports are vendor-independent SystemVerilog. A surrounding picture decoder supplies parsed slice/component payloads and performs inverse quantization, inverse transform, scan mapping and picture assembly. The bitstream syntax is described by Apple in [SMPTE RDD 36:2022, §7.1](https://pub.smpte.org/pub/rdd36/rdd36-2022.pdf).

## Streaming contract

- Submit one component with `start_valid && start_ready`. `log2_blocks` accepts 1 through 5 (2, 4, 8, 16 or 32 blocks). Supply 1–4 valid bytes at the high end of each accepted 32-bit word, first bit in bit 31. Set `in_last` on its final word.
- Each accepted `coeff_valid` event carries a sparse scan index and signed 16-bit value. All DCs are emitted, including zero. AC events cover only nonzero coefficients. The decoder can consume a short zero run and its following Rice level together. Other codes use the separate run and level stages.
- A consumer may hold `coeff_ready` or `done_ready` low. Treat coefficients as provisional until the terminal handshake. Status 0 accepts the component. Status 1 rejects the block count, 2 the word byte count, 3 a malformed or truncated code, and 4 an out-of-range value or scan position. On error discard the component and stop supplying its remaining payload. Synchronous reset aborts a component.

## Run the regression

From the repository root, use Python 3, Verilator 5, Make and a C++17 compiler. The command creates a temporary build and needs no external media.

```sh
python3 codecs/prores/tests/verify_coefficients.py
```

The Python generator encodes known DC and sparse AC values independently of the RTL. The C++ harness checks the original values and indices at the interface. It replays 75 cases continuously and with variable input word lengths, input stalls and output backpressure. Coverage includes adaptive Rice and exponential codes, both signs, the last legal slot, overflow, malformed padding and reset while a coefficient is held.

Verilator 5.020 reproduced **4,654 coefficient events per mode**. The 128-event dense case took 132 clocks with continuous handshakes. The generated vectors have SHA-256 `13429efe9f0104102f740935036d7703d91202cd982d99e89b7a509e40ac6ab1`. These measurements cover one coefficient kernel.

## Agilex 5 provenance

The checked-in RTL is the unchanged project-owned `agilex5-hevc-av1/work/prores/entropy-prefix-trial/rtl/prores_coefficients_paired.sv`, SHA-256 `32f136f5e205b85d8f812378afab5e802216bf3edc75deb98a6799cc39dd18b3`. The handshake harness is adapted from the same project’s `verify/prores_coefficients_tb.cpp`. This repository generates its own synthetic test data.

In the original full coefficient replay the paired version reduced continuous-handshake cycles from 27,183,074 to 26,079,376 (4.06%). With backpressure the reduction was 3.50%. A matched, single-seed, virtual-pin Quartus Prime Pro 26.3 build 114 fit on `A5ED065BB32AE6SR0` used 792 ALMs and reported 106.83 MHz for the paired version. The scalar control used 769 ALMs and reported 109.40 MHz. At the 7 ns target the respective setup slacks were −2.361 ns and −2.141 ns. The replay command above exercises functional behavior. Integrated timing and frame rate depend on the complete target datapath.
