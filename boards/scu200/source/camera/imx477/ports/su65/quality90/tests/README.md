# Late tile error with a full coefficient queue

Run `ports/su65/quality90/tests/run.sh STAGED_ROOT` with a staged quality90
candidate containing the four-slot queue. The script reads that tree and
compiles into a fresh temporary directory printed at startup. It uses
Icarus 12.0 from `SCU200_IVERILOG_ROOT` or
PATH. Set `SCU200_AV1_FIXED_ASSETS` to locate the pinned generated DCT and
CDF data.

The test instantiates the staged encoder, picture store, transform worker,
queue, tile syntax and arithmetic writer. A small DDR endpoint supplies
128×64 pictures with 0 or 255 samples, opposite inter reference pixels and
periodic write stalls. The test checks both signs above magnitude 400,
tracks every queued row through its 10-bit packing, and stalls byte output.

The bench forces the writer into WAIT_RANGE so all four queue slots fill.
After nine cycles stalled in START_BLOCK it forces the writer error for one
clock. The picture store must enter RECON_FLUSH, wait for outstanding writes,
discard all queued rows and report a rejected result without advancing LAST.
After five cycles of result backpressure the bench accepts the result and
encodes a 32-block key picture. It repeats the error and recovery with a
valid reference. There is no reset between the four submissions.

Icarus reported `SU65_QUEUE_ABORT_PASS`.
The earlier implementation failed at the reconstruction
flush check. The original SELECT transition honored abort only with
parallel tiles, stranding the encoder in RETIRE on a late single-tile error.

The runner applies Icarus compatibility edits to disposable copies. It
omits the CDF string parameter type, resolves the declared header width,
names the nested generate index with a localparam and initializes constant
inverse-transform lanes procedurally. The picture store and coefficient
queue are compiled directly from the stage. This test
checks recovery. It excludes the fault cause and hardware cadence.

## Thirty-picture refresh

The `quality90g30` build already applies this overlay. Run the test directly on
the staged candidate. For a private copy of the older `quality90` stage only,
apply `periodic.py` once before testing. The runner detects the counter.

```bash
ports/su65/quality90/tests/run.sh STAGED_ROOT
```

The five-bit counter advances only when the encoder's good result is
accepted. Rejected results preserve the counter and the previous LAST bank.
A full reset clears both and starts a fresh sequence. A periodic key uses
the existing key syntax, DC prediction and key packet tag. Reads of old
reference data can still occur, and the key prediction ignores those data.

The periodic check uses 128×16 pictures to run through two refresh
boundaries. Six failed attempts precede successful pictures 0, 1, 29, 30,
59 and 60. The test compares the internal phase with the accepted count
every cycle, including stalls and retries, then checks the key tag and the
OBU following each temporal delimiter. On a copy of the corrected stage
with the overlay, Icarus reported `SU65_PERIODIC_PASS frames=61 failures=6`
and sequence headers exactly at indices 0, 30 and 60.
