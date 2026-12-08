# AVC CABAC arithmetic and context initialization

`avc_cabac_bin_decoder.sv` implements the H.264 binary arithmetic engine as a single ordered stream. The byte-to-bit reservoir, CABAC syntax and context-index selection, context storage, and slice reconstruction connect above this interface. The tables and arithmetic follow H.264 §§ 9.3.1.2 and 9.3.3.2 and Tables 9-44 and 9-45. [ITU-T H.264](https://www.itu.int/rec/T-REC-H.264)

All transfers occur on a rising clock edge when both `valid` and `ready` are high. Hold a producer's data stable while `valid` is high and `ready` is low.

| Signals | Contract |
|---|---|
| `start_valid`, `start_ready` | Begin arithmetic initialization after reset, a failed initialization, or a completed terminate-one response. Present the RBSP bitstream starting at its first CABAC offset bit. |
| `bit_valid`, `bit_ready`, `bit_data` | Supply one RBSP bit per handshake in stream order. Initialization consumes nine bits, most significant first. Renormalization consumes one bit per shift. Bypass consumes one bit and terminate-one leaves subsequent bits in the upstream reservoir. |
| `start_done`, `start_error` | `start_done` pulses after the ninth bit. `start_error` is set for initial offsets 510 and 511 and is cleared on the next start or reset. Commands become available after a successful start. |
| `cmd_valid`, `cmd_ready`, `cmd_mode`, `cmd_state`, `cmd_mps` | Submit a decision (`0`), bypass (`1`), or terminate (`2`). Decision requests supply `pStateIdx` and `valMPS` from the caller's context store. |
| `rsp_valid`, `rsp_ready`, `rsp_bin`, `rsp_context_valid`, `rsp_state`, `rsp_mps`, `rsp_error` | Receive the bin and, for decisions, the updated probability state and MPS. Mode `3` yields `rsp_error` and leaves the interval unchanged. Response and interval remain stable under backpressure. |
| `cod_range`, `cod_offset` | Live arithmetic interval registers. On a valid response they hold the completed operation's state, including any renormalization. |

The arithmetic engine buffers one response. It can accept the next command on the edge that retires the previous response. A decision that needs zero renormalization shifts takes one clock from request to response. For a terminate-one result, the next arithmetic start can also be accepted on the response retirement edge. The caller interprets the bin as slice end or I_PCM and enforces RBSP alignment and trailing syntax. Synchronous `rst` clears in-flight state and drops pending results.

## Slice bit feeder

`avc_cabac_slice_feeder.sv` accepts successful VCL events from the AVC header parser. The prefetched window has up to 18 RBSP bytes, right-aligned with the oldest byte in the highest occupied lane. `event_cabac_start_byte` is the byte index after the NAL header. The feeder skips the header bytes, starts the arithmetic engine, and presents each remaining byte MSB first. It retains one continuation group of up to three bytes while the prefix is being consumed. Continuation groups place the oldest byte in the low lane and can mark the final group with zero bytes.

`source_exhausted` indicates that the feeder received the end marker and has delivered all buffered bits. A `bit_ready` request at that point sets `slice_error`. A continuation framing fault also sets `slice_error` and closes the input because the upstream framer drops the rest of that NAL. After the syntax engine finishes the slice or handles a fault, assert `slice_finish` to discard buffered bits and drain through EOP. The feeder pulses `slice_complete` once it can accept the next header. `slice_error` remains available through completion and clears on the next event or reset. On a decoder fault, the scheduler resets the stalled arithmetic engine before starting a new slice.

## Context initialization

`avc_cabac_context_init.sv` maps signed 8-bit `coeff_m` and `coeff_n` and signed 7-bit `slice_qpy` to the decision context. It clips `SliceQPY` to 0–51, applies a signed arithmetic shift to the coefficient product, and clips the intermediate probability state to 1–126 before deriving a 6-bit `pStateIdx` and `valMPS`. [H.264 § 9.3.1.1](https://www.itu.int/dms_pubrec/itu-t/rec/h/T-REC-H.264-202408-I%21%21TOC-HTM-E.htm)

`avc_cabac_context_rom.sv` returns signed coefficients one clock after `req_valid`. Model `0` selects I slices, and models `1`–`3` select P/B `cabac_init_idc` values `0`–`2`. The table covers the 4:2:0 context indices through 459 and contains 1,787 defined entries. `rsp_valid` identifies the fixed-latency response and `coeff_valid` qualifies its coefficients. I-slice indices 11–59, terminate index 276, and indices 460–1023 return an invalid zero coefficient pair. The ROM has no ready signal. The caller can pace requests to match its context-store write bandwidth. The tuples were extracted from H.264 Tables 9-12 through 9-24 and independently cross-checked against OpenH264. [ITU-T numeric tables](https://www.hlevkin.com/hlevkin/Standards/H.264-201602-LatestStandards.pdf#page=249) · [OpenH264 comparison](https://github.com/cisco/openh264/blob/master/codec/common/src/common_tables.cpp#L360)

## Run the standalone tests

From the repository root, use Python 3.11 or newer, Verilator, Make, and a C++17 toolchain.

```sh
python3 loadouts/hawkeye/transcoder/avc_uhd/cabac/test_cabac.py
```

The test compares 40,198 commands and 1,176 arithmetic initializations against a separate Python oracle with three handshake schedules. It checks all 1,024 combinations of range class, probability state, MPS polarity, and MPS/LPS outcome, including seven-bit renormalization and exact bit consumption. Separate tests exhaust all 8,388,608 signed initializer input combinations and every ROM model/address, and check the coefficient stream against an independent hash.

The feeder test covers split nine-bit initialization, input and output stalls, prefix and continuation EOP, truncation, and discard. Pass `--sony-vectors "$SONY_VECTORS"` to include the private original-camera parser seam fixture. The suite compares every payload bit of the three selected I/B/P slices and checks the corresponding arithmetic initialization.

Supply `--sony-skip-vectors "$SONY_SKIP_VECTORS"` to check the first `mb_skip_flag` in each original P/B slice against stock FFmpeg. This test joins the feeder, arithmetic engine, ROM and initializer with the same [skip syntax RTL](../syntax/avc_cabac_mb_skip.sv). The compact fixture preserves the original CABAC bytes and places the first byte in the test header window, so initialization crosses into the continuation stream. Synthetic inputs exercise both skip results. [Sony slice and skip receipt](sony-slice-feeder.json)
