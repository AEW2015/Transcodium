# LPDDR5 playback transport

[record.py](../record.py) sends each frame through the existing [Linux queue driver](../../../../../../../host/scu200_transcode.c). The image identifies itself as `yuy8` in the input format register. [replay.py](replay.py) checks the queue signature, format, depth and both capacities before resetting the queue. A camera image such as `cam8` will fail the format check.

| Region | Slot 0 | Slot 1 | Bytes per job |
|---|---|---|---:|
| Packed YUYV input | 0x80000000 | 0x80400000 | 4,147,200 |
| CPR8 diagnostic result | 0x80800000 | 0x80c00000 | up to 4,194,304 |

These are device addresses. The driver owns the host DMA buffers. Each 4 MiB slot is reused only after its previous job retires. The FPGA writes the input packet into LPDDR5, waits for the write response, then reads the frame into the two encoders. It stages a combined raw, AV1 and AV2 packet in the result region and fences its PCIe writes before publishing completion. Clip length is independent of this 16 MiB memory window. The host must keep supplying frames during playback.

The input payload requires 124.416 MB/s at 30 fps. A maximum-sized result adds 125.829 MB/s. LPDDR5 carries one write and one read per payload, up to 500.49 MB/s total before protocol overhead. These are calculated bandwidth requirements. Codec bitrate counts the native encoded packets separately from the diagnostic raw data and DMA padding.

The host prefetches one frame while servicing the two queued jobs. The callback receives a zero-based index, padded I420 reference, CPR8 bytes and elapsed milliseconds from the start of a successful enqueue ioctl through the return of its reap ioctl. This interval includes queueing, driver copies and host scheduling. The reported transport fps divides the number of frames by the interval from first enqueue to final reap. The recorder uses the FPGA timestamps to calculate source cadence.

## Offline checks

From the repository root, run both suites with Python 3, Verilator 5 and a C++ compiler.

```sh
boards/scu200/source/camera/imx477/ports/dual/playback/hw/transport/test.sh
```

For the host checks alone, run `python3 -B test_replay.py` in this directory. This runs nine mocked Linux ioctl tests, including 259 frames through two slots, queue stalls, descriptor ordering, wrong firmware and failed source validation.

The RTL test uses the common queued transport with the [playback shell parameters](../vivado/yuy8.tcl), a PCIe root model, AXI memory and deterministic synthetic codec data. It submits three full-sized frames through two slots, checks every source and returned result word, and verifies the DMA fences and completion descriptors. The offline pass on 2026-12-16 transferred 12,441,600 input bytes, 10,200,224 output bytes including PCIe padding and 22,641,824 DDR bytes in each direction. Codec correctness, physical link timing and sustained frame rate require separate checks.
