# SU65P quality90 entropy engine

The quality90 staging script includes this step. To try just the entropy
engine, first stage the SU65P real-time profile in a private candidate tree,
then run `python3 -B ports/su65/quality90/entropy/apply.py STAGED_ROOT` once.
It requires the compact Q80 context bank and the real-time token overlay.

A single 16-column generator handles Y, Cb and Cr in succession. It accepts
one complete row per ready/valid handshake. After each row it looks up the
last nonzero scan position and retains the maximum across rows. Each base
symbol needs three clocks before range extensions or stalls. Five bounded
neighbor reads resolve in parallel. A stack of nonzero coefficients restores
forward order for sign and Golomb tokens. The stack covers all 256 entries,
including the most negative signed 18-bit level. Scan positions outside
chroma's 8×8 raster are ignored. The engine itself imposes no frequency cap.

A 64-entry FIFO holds address, symbol, maximum and adaptation flag together.
It lets the generator begin the next plane while the arithmetic writer
consumes previous commands. Mode syntax retains priority. Full stalls the
producer, and finish waits for both the FIFO and writer to drain. The FIFO,
level rows, capped neighbor levels and sign stack request distributed RAM.
The existing CDF and tile byte memories are unchanged. Only integrated
implementation reports can establish the resulting resource use and timing.

## Local check

Run `ports/su65/quality90/entropy/check.sh` from the project directory.
An optional argument points at an existing single-tile cam5 baseline with
no SU65P overlays. The default stages one privately. The check uses Icarus
from `SCU200_IVERILOG_ROOT` or PATH. It prints a
temporary directory with both runs' traces. Icarus 12 needs the CDF filename
parameter untyped, so the check changes only the simulation copies.

The baseline and reduced engines process the same synthetic coefficients.
The test compares every accepted symbol and CDF interval and every output byte.
The mixed-range case covers 46,433 commands and 5,887 bytes. Three dense
64-block tiles add 19,580 commands, exercise a full FIFO and must each
average at most 500 clocks per block. The threshold applies to this
fixture only. Capture, transforms, memory traffic and transport are outside
the simulation.
