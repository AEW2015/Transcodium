# SCU200 UART AVC diagnostic

The image runs one 1920×1080 AVC I_PCM picture through the diagnostic encoder and decoder at a 100 MHz fabric clock. The FPGA generates the sample pattern, compares all 3,133,440 padded decoded samples, and reports the encoded byte count and CRC32. The host compares that record with an independent Annex B model. The UART protocol uses 115200 baud and replies to `T` with `AVC1`, a pass byte, and the little-endian byte count and CRC32.

## Rebuild and simulate

From `boards/scu200/source`, use the local SCU200 Vivado environment and Rev B UARTB XDC. Vivado implements the RTL and Bootgen packages the Spartan UltraScale+ programming image. Generated files live in an ignored `work/avc-pcm-uart.*` directory. [AMD PDI generation instructions](https://docs.amd.com/r/en-US/ug908-vivado-programming-debugging/Generating-a-Programmable-Device-Image-PDI-on-Spartan-UltraScale-FPGAs)

Set `SCU200_VIVADO_LOCK` to the shared build lock when other Vivado jobs use a specific lock file.

```sh
SCU200_LAB=/path/to/scu200 tests/codec-coverage/board/build.sh
tests/codec-coverage/board/sim.sh
```

The expected reply is `status=1 bytes=3549630 crc32=c2c31d2e`. The simulation checks two consecutive transactions against the host model.

Vivado 2026.2 routed the 100 MHz image with +7.349 ns setup slack, +0.032 ns hold slack, 283 LUTs, 269 registers, and zero BRAM or DSP blocks. On December 6, the SCU200 Rev B on Geto returned the expected record on both consecutive physical UARTB requests after a volatile JTAG load.

## Hardware smoke test

Use the standalone PDI via volatile JTAG on an independently powered SCU200 Rev B with PCIe disconnected. The image exposes UARTB and drops the PCIe link. On Geto, both UART requests passed with the PCIe driver detached and bus mastering disabled. Subsequent JTAG loads of the HEVC and LPDDR5X bring-up images failed during the configuration end command. The previously verified PCIe-only image recovered the Gen4 ×4 link. After a bench-side SCU200 power cycle, the HEVC image loaded and its two-picture replay matched the retained capture. Confirm the board and cable identity before programming.

After the program completes, invoke the UART checker with the board's UARTB device.

```sh
python3 tests/codec-coverage/board/check_avc.py /dev/serial/by-id/your-scu200-uartb
```

The checker restores the serial settings on exit. PCIe DMA, external memory, and the staged HEVC/ProRes-to-AVC joins have separate hardware qualification gates. [Codec simulation coverage](../README.md)

## PCIe diagnostic build

From `boards/scu200/source`, enable the diagnostic with the `avc-selftest` build option. The optional ProRes image retains the PCIe endpoint, LPDDR5X controller, and codec datapath. The AVC test runs once per platform reset in the 250 MHz PCIe clock domain and publishes its result at BAR0 offsets `0x180` through `0x18c`. Queue resets preserve the result. The test consumes no DMA or external memory bandwidth.

```sh
vivado/run.sh prores route avc-selftest
tests/codec-coverage/board/sim_pcie.sh
```

The XSim test drives the PCIe completer and BAR front end. It checks the disabled and enabled register maps, completion backpressure, two platform resets, and the independent AVC byte count and CRC. It also confirms that BAR writes and queue resets preserve the latched result.

Vivado 2026.2 validated the ProRes block design and completed full-shell synthesis with the diagnostic enabled. In matched out-of-context implementations of the BAR block, the diagnostic added 251 LUTs and 281 registers, with no BRAM or DSP use. The enabled BAR block routed at 250 MHz with +0.970 ns setup and +0.032 ns hold slack. Full-shell route and native readback remain pending.

After loading the routed image and a reviewed codec driver that includes `SCU200_CODEC_AVC_SELFTEST`, read the status through the codec device node.

```sh
python3 tests/codec-coverage/board/check_avc.py --pcie /dev/scu200-codec-0000:01:00.0
```

This diagnostic generates its own input picture. Native ingest of host-supplied AVC access units requires the separate AVC raster reconstruction and AV1 integration.
