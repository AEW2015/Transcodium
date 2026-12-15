# Streaming AV1 tile writer

The range encoder produces up to seven data bytes and a carry per flush.
A carry increments the previous non-`FF` byte and turns trailing `FF` bytes
into zeroes. The writer keeps that unresolved byte and a 24-bit count of
trailing `FF` bytes. It emits the resolved run while holding the incoming
chunk, so a stalled receiver sees stable data. The count bounds a single
run, independent of total tile size. Overflow or a carry before the first
byte rejects the tile.

A stream of `FF` bytes can defer output until a later chunk or termination.
The final flush resolves every pending byte. The writer asserts `done`
after the last transfer. The surrounding encoder handles picture aborts.

From the camera project, run `ports/su65/stream/writer/test.sh` with Icarus
12. The test accepts a path to the staged `entropy_step.sv` as its optional
argument. By default it reads `rtl/common/entropy_step.sv` and
`tests/model.py` under `boards/scu200/source`. Override these roots with
`SCU200_CAM5_SOURCE` and `SCU200_SOURCE_TESTS` respectively. The test
uses Icarus from `PATH` or the unpacked package in `SCU200_IVERILOG_ROOT`.
It compares every transfer with the Python model's unlimited-precision
arithmetic, exercises long runs on both sides of a carry, stalls the output,
and resets during an unaccepted transfer.
