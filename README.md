# Transcodium · CertusPro-NX AV2

A low-delay AV2 encoder for the Lattice CertusPro-NX PCIe Bridge Board, LFCPNX-100 LFG672. The FPGA accepts raw 320×240 I420 pictures at 30 fps and returns native AV2 packets. The host supplies pixels and a byte ceiling. Motion estimation, reconstruction, rate decisions and packet formation run in RTL.

**This branch tests the 80 kb/s class.** The 30-frame budget accepts 9,975–10,500 bytes (79.8–84.0 kb/s). A budget is a ceiling. The branch name does not establish a 160 kb/s mode.

| Profile | Implementation | Evidence |
|---|---|---|
| Guard | [Board RTL](rtl/guard) and [PCIe wrapper](fpga) | Routed and replayed over PCIe |
| Foil | [Experimental RTL](rtl/foil) | Verilator and stock AV2 decode |
| Half2 | [Autonomous refinement RTL](rtl/half2) | Verilator and stock AV2 decode |
| Coast2 | [Eight-sample refinement and chroma trial](rtl/coast2) | Verilator and stock AV2 decode |

All four use [shared RTL](rtl/common). See [architecture](docs/architecture.md), [hardware build](fpga/README.md) and [flight results](results/README.md). Software quality parity remains open.

## Simulate a stream

Use Linux x86-64, Bash, Python 3, a C++17 compiler, Make and Verilator. The checked build used Verilator 5.032. Each run needs a new output directory.

```bash
./build.sh guard
python3 -B tests/run.py guard build/demo
./build.sh foil
python3 -B tests/run.py foil build/second
./build.sh half2
python3 -B tests/run.py half2 build/third
./build.sh coast2
python3 -B tests/run.py coast2 build/fourth
```

The default generator makes a deterministic moving pattern. For your own clip, supply exactly 30 raw planar 8-bit YUV420 frames, 3,456,000 bytes total.

```bash
python3 -B tests/run.py guard build/check --input flight.i420 --cap 10379 --decoder /path/to/avmdec
```

The runner writes stream.obu, padded feedback.yuv, core.csv, trace.log and result.json. With a compatible stock AV2 decoder it requires every visible reconstructed byte to match. Without a decoder the result records that decoding was skipped. Cycle counts are simulation measurements and exclude host transfers. The simulation uses [a narrow memory model](rtl/common/ebr.sv). The board flow uses device primitives.

Run `python3 -B tests/check.py` to verify input manifests, descriptor framing and the paired benchmark tables without hardware or footage. The optional [container build](tests/build-container.sh) requires an existing local image with the same tools.

## Scope and licensing

This is an independent hardware branch. It contains source and compact measurement tables. Vendor IP, bitstreams, raw video, decoded video, the external decoder and local credentials are excluded. The [project license](LICENSE) covers project code except where otherwise marked. The Linux driver is [GPL-2.0-only](host/COPYING). See the [AVM notice](licenses/LICENSE.avm) for the reference implementation. No patent license is implied.
