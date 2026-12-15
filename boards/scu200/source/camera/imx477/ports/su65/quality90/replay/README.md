# Direct i421 replay on SCU200

The [quality90 staging script](../apply.py) runs `apply.py STAGED_ROOT` on the split replay design after the standard realtime changes. The application keeps the two-slot Linux queue and i421 ABI. Each legal input has exactly 3,133,440 bytes of planar I420 for a 1920 × 1088 coded frame. Use `--read-window 2` or `--read-window 4` when staging. Source and result buffers have 32-byte alignment, as does the submitted result capacity. The original 320 KiB result limit includes space for headers outside the 192 KiB entropy store.

The [read window](i421_read_window.sv) reserves four 32-byte lines per tag in distributed RAM. It limits requests to a 128-byte boundary, including the first and last partial requests from an offset source. A shared completion decoder accepts separate or straddled PCIe responses, checks the tag, address, remaining byte count, status, size, mask and framing, and releases each tag's data in issue order. Validated lines pass through the existing 288-bit codec crossing. The application's packet LPDDR port remains inactive. The encoder's source and reconstruction surfaces still use LPDDR.

The [request scheduler](requester.svh) can read the next submitted source during the first encode. Its descriptor remains immutable in the BAR until it owns the output path. The elapsed cycle count in each CQ entry starts on dispatch to that output path, so it excludes any earlier prefetch. Each posted write carries one aligned 32-byte result line. The scheduler finishes a two-beat write before offering a new read. After the last line it drains outstanding input reads, then reads back the first DWORD of the last posted line on tag 31. Slot completion requires that fence response. The shared [writer and queue control](../../transport/cam3_body.svh) cap writes at the submitted size and report an overflow after draining the remaining bytes.

A malformed input completion can leave part of a frame in the codec crossing. Recovery therefore flushes the codec and advances the queue epoch. Soft reset also fences posted writes. Function-level reset preserves held requests, pending tags and any second write beat. A foreign completion cannot retire an outstanding request. If the real terminal never arrives, a hard link reset clears the outstanding tags.

## Reproducing the RTL checks

Run from the camera project with an existing split replay tree, either the original transport or a staged quality90 build. The script makes private copies for Icarus and expands one whole-array assignment in the copy of the BAR.

```sh
stage="$replay"
bash ports/su65/quality90/replay/test.sh "$stage"
FRAME=3133440 WINDOWS=2 bash ports/su65/quality90/replay/test.sh "$stage"
FRAME=3133440 WINDOWS=4 bash ports/su65/quality90/replay/test.sh "$stage"
```

The short regression uses 8 KiB sources and windows of 2, 4 and 8 tags. It checks two SQ/CQ owners, each input byte, the keep and last markers, swapped response pairs, split and unsplit returns, two tags sharing a beat, a 32-byte source offset, a failed fence, overflow, malformed input, software reset, FLR and hard link reset. It also streams a full 192 KiB output under RQ stalls while the second input starts and checks a software reset after one posted line.

The full-frame regression restores the real frame length and repeats the queue and recovery cases. Its first input has a minimum 250-cycle PCIe response delay, swapped replies within every pair and an ingress consumer accepting one line per six PCIe cycles. Timing starts when the host model enables reads and ends on the last accepted frame beat.

| Tags | First frame bytes | PCIe clocks | MB/s at 125 MHz |
| ---: | ---: | ---: | ---: |
| 2 | 3,133,440 | 3,745,441 | 104.6 |
| 4 | 3,133,440 | 1,872,769 | 209.1 |

These figures measure the simulated input path. The regression models the PCIe endpoint and the codec side of the ready/valid ports. Frame rate, timing closure, whole-design utilization and VMAF require separate measurements.

## Application resource estimate

The SCU200 build's out-of-context synthesis reports for `microblaze_v_preset_user_application_0` give the following application counts. Candidate `YNJWOU0Z` uses 7,583 fewer LUTs with twice the outstanding reads. These counts cover the transport and queue logic only. Whole-design utilization can change during placement and routing.

| SCU200 candidate | Read window | LUTs | LUTs used as RAM or shift registers | FFs | BRAM tiles |
| --- | ---: | ---: | ---: | ---: | ---: |
| `i6wCA57s` standard replay | 2 | 9,786 | 1,012 | 11,577 | 0 |
| `YNJWOU0Z` direct replay | 4 | 2,203 | 188 | 3,344 | 0 |
