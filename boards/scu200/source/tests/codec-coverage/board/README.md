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

Vivado 2026.2 routed the 100 MHz image with +7.349 ns setup slack, +0.032 ns hold slack, 283 LUTs, 269 registers, and zero BRAM or DSP blocks. Physical UART replay remains open.

## Hardware smoke test

Use the standalone PDI via volatile JTAG on the SCU200 Rev B. The image exposes UARTB. It replaces the PCIe personality while loaded, so idle and detach the existing SCU200 PCIe driver using the bench procedure before programming a card installed in a live host. Keep the known-good native image available for restoration. Confirm the board and cable identity before programming.

After the program completes, invoke the UART checker with the board's UARTB device.

```sh
python3 tests/codec-coverage/board/check_uart.py /dev/serial/by-id/your-scu200-uartb
```

The checker restores the serial settings on exit. PCIe DMA, external memory, and the staged HEVC/ProRes-to-AVC joins have separate hardware qualification gates. [Codec simulation coverage](../README.md)
