# Linux LPC7 interface

The Linux driver and split transport are specific to the CertusPro-NX reference bench. See lpc7.h for the ioctl ABI and split_format.h for the pilot records. The driver expects a Gen3 ×4 link, the LPC7 signature, a 4 KiB BAR0 and the fixed PCIe topology in probe_lpc7. The endpoint is 0000:07:00.0, behind 0000:06:00.0 and 0000:05:00.0.

## Offline checks

Run these from the checkout root. The C test uses a C11 compiler. The Python test uses the synthetic payload and mixed envelope produced by tests/simulate.sh. Neither opens the device.

    ./linux/build.sh test
    python3 -B linux/smoke.py

The C test exercises short and boundary-length pilot tiles, partial writes, stale generations, invalid descriptors and corruption. The Python test checks split reassembly and rejection of malformed envelopes.

## Optional module build and hardware smoke test

With a kernel build toolchain and headers for the target, run the following command. KDIR defaults to the running kernel's build directory. This builds build/linux/lpc7.ko without installing or loading it.

    ./linux/build.sh module

Only on an idle reference system with an independently verified matching image and driver already active, use one of the following commands. Each command resets the device session and sends one synthetic image using the exclusive driver interface. The scripts do not program the FPGA or change drivers.

    python3 -B linux/smoke.py --board mixed
    python3 -B linux/smoke.py --board split

The mixed test checks four interleaved tiles. The split test reads the committed pilot separately and recombines its tile with the upper records. Both compare quantizer decisions, lengths and native packets with the local simulation. They tolerate different transport interleaving. A single comparison does not measure latency, rate control over time or repeatability.

The driver sources are covered by GPL-2.0-only as identified by their SPDX headers. The license text is in COPYING.
