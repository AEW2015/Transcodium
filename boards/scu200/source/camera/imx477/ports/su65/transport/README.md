# Direct cam3 DMA for the compact SCU200 image

Run `python3 ports/su65/transport/apply.py STAGED_ROOT` once after preparing a paired-fast image. The SU65 build script invokes it automatically. It keeps the original BD pin list, clock rewrites, BAR and CQ/CC decoder. The split shell still connects LPDDR S0, with its request pins held inactive. The picture engine continues to use S1. The Tcl guard rejects incompatible camera modes.

The Linux two-entry queue retains its signature, capacity, fourcc, sequence numbers, tag, PTS, keyframe flag, byte counts, elapsed cycles and reset epochs. Only one descriptor runs at a time. The optional stage telemetry aperture reads as zero. Only a four-byte little-endian `cam3` request is accepted. A checked request crosses to the camera as a single token. The token FIFO's synchronized pointers carry request availability. Its data output is unused, and the camera side supplies the constant end marker. The existing byte-wide egress FIFO and codec memory drain handshake remain in place.

The transport sends every 32 output bytes as a two-beat PCIe write and zero pads the last line. This uses the driver's 32-byte-aligned allocation contract. No write crosses a 4 KiB boundary. A one-DWORD read of the final written line must return the expected tag, address, length, payload and framing before success is published. The input read uses tag 0 and the fence uses tag 31. The endpoint must enable requester client tags.

A failed job may have modified its own output buffer before its final length is known. The driver receives an error, zero logical result bytes and the in-bounds transferred count. If the frame exceeds a smaller submitted capacity, writes stop at that capacity, the last write is fenced, and the surplus bytes are discarded. A missing terminal at the device limit resets the queue without publishing a result. Software reset and codec faults flush the CDC and fence posted writes. FLR stops new PCIe requests while honoring an already offered beat, its tail and accepted reads. Hard link reset abandons those invalidated transactions.

## SCU200 resource comparison

The two Vivado 2026.2 out-of-context synthesis reports for `microblaze_v_preset_user_application_0` measure the PCIe application alone. Both use zero BRAM, URAM and DSPs.

| Staged SCU200 build | Logic LUTs | Memory LUTs | Total LUTs | Registers |
| --- | ---: | ---: | ---: | ---: |
| original | 7,142 | 1,484 | 8,626 | 9,683 |
| direct cam3 | 1,681 | 40 | 1,721 | 2,811 |

The 6,905-LUT reduction is measured at the same synthesis stage. Check the routed hierarchy for the whole design, where unused interfaces can be trimmed further.

## Offline regression

Use an unmodified staged paired-fast tree and Icarus on PATH. An optional `IVL` environment variable selects a local installation's `usr` directory.

```sh
bash ports/su65/transport/test.sh "$baseline"
```

The test copies only the required sources, applies this overlay, and expands one unchanged BAR array assignment in the simulation copy for Icarus compatibility. It drives the real PCIe CQ/CC pins at an 8 ns period, models the codec at the PCIe side of the CDC, checks RQ data under backpressure and supplies RC completions. It covers two queued descriptors, low-address rollover, partial and exact lines, invalid descriptors, bad command bytes, malformed count, wrong tag, damaged readback, capacity exhaustion, software reset, codec error, FLR, hard link loss and queue reuse. A second run reduces the hardware limit to 64 bytes for terminal-boundary cases.

```text
PASS cam3 BAR queue, payloads, readbacks, capacity, tags, reset and FLR. tokens=9 writes=11 fences=8 epochs=6
PASS missing terminal at device limit, bounded discard, exact limit and recovery
```

These tests do not simulate the hard PCIe block, XPM internals or physical camera.

## Clock-crossing simulation

Run `bash ports/su65/transport/bridge.sh "$staged"` on a completed serial or wide staging directory. This separate XSim test compiles the actual XPM asynchronous FIFOs at 125 MHz and approximately 187.5 MHz, starting at different phases. It fills both directions, requests a flush, withholds LPDDR drain completion, checks for stale transfers, then verifies 96 requests and 1,025 bytes with output stalls and FIFO wrap. It checks handshake behavior. Inspect the routed CDC report separately.
