# AV1 camera tile reads on Bank A

`av1_camera_axi_lines.sv` accepts packed 1920×1080 NV12 byte offsets from two tile readers. It maps luma and chroma to separate aligned surface bases and translates each cache miss to one 256-bit Bank A read at requester ID 2. Each tile retains one luma and one UV line so consecutive 64-bit words can reuse the same native read. Round-robin issue selects between two pending misses. The output preserves requester order and responds on the original tile port.

Keep the surface active until the tile readers finish and the adapter accepts the surface finish handshake. An invalid offset, malformed response or AXI error produces a tagged error on its tile port and a sticky surface error. The drain consumes a malformed multi-beat response through the terminal bit before the surface can retire.

The directed simulation covers aligned first and final plane words, interleaved cache reuse, a separate UV base, AXI and response stalls, range faults, malformed response drainage and replacement of the scaled surface. This module supplies the same-clock data path. The P1 route still needs the existing memory clock crossing and an end-to-end slot and lease fence around both readers. [Read and fence simulation receipt](camera-bank-a-line-result.json)

```sh
python3 loadouts/hawkeye/transcoder/av1/mode/bank_a/test_av1_camera_axi_lines.py \
  "$BANK_A_RUN" --verilator "$VERILATOR"
```

Quartus Prime Pro 26.3 Build 114 synthesized the test-verified adapter for the 10AX048E4F29E3SG with zero errors and five warnings. The standalone estimate is 899 ALMs and 1,401 registers. To reproduce, set the project and top name to `av1_camera_axi_lines`, add the adapter source and constrain `clk` to 8 ns. Run `quartus_syn av1_camera_axi_lines -c av1_camera_axi_lines`. [Synthesis receipt](camera-bank-a-line-arria10-synthesis.json)
