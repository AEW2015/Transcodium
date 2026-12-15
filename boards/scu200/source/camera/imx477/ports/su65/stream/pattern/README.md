# Camera stream regression

From the camera project, set `stage` to a tree created by `ports/su65/stream/stage.py`.
Each command uses a fresh `pattern.*` directory there. The optional count
selects how many successful frames to verify after any injected fault.

```bash
testbench=ports/su65/stream/pattern/run.sh
"$testbench" "$stage" 2
"$testbench" "$stage" 2 --overflow
"$testbench" "$stage" 2 --reset
```

The test uses Verilator, Make and C/C++ compilers on `PATH`. Set
`SCU200_LIBAOM_SOURCE` to the libaom source directory and
`SCU200_LIBAOM_BUILD` to its matching build containing `libaom.a` and
generated config headers. Use absolute paths because the test runs in
a fresh directory. Host verification also needs FFmpeg with libdav1d.
Set `SCU200_CAMERA_FFMPEG` to override the FFmpeg executable.

VIO selects the 30 Hz moving RAW12 bars after 16 reset clocks. The CSI
outputs are idle and the two clocks run together with ideal CDC transfers.
The test runs the staged camera processing, input FIFO, strip buffering,
encoder and entropy writer. It exercises no physical MIPI link or clock
timing. Capture of the internal I420 words is a simulation probe.

* The sink pauses four clocks out of every 127. Every stalled byte and its
  flags must remain stable. `cycles.log` gives first and last byte transfers
  relative to RAW12 start of frame, in codec clocks. The first must precede
  the final visible RAW12 pair and the last must precede the next frame.
* With `--overflow`, the sink stops after eight accepted bytes until the
  input FIFO overflows. The pending ninth byte transfers before the stalled
  terminal abort. The receiver discards the partial tile. The next frame
  must succeed without a reset.
* With `--reset`, the codec resets for one clock during a pending transfer.
  The camera keeps running. The next frame must start on the next RAW12 SOF.

`verify.log` reports success after checking every accepted I420 byte against
the independent pattern model, every complete tile against the period-one
quality90 oracle, and each decoded frame against its reconstructed pixels.
`pattern.ivf` contains only complete keyframes in display order. Its timestamps
start at zero. The original capture ticks and sensor IDs are in `cycles.log`.
