# Sony AU2 whole-picture backpressure replay

The three-cycle stall run decoded all eight original AU2 VCLs on one RTL instance. All 12,441,600 captured I420 bytes matched the independent FFmpeg raster and the zero-gap capture. Both schedules used the same compiled sources, matched the same reference fetch and residual counts, and reached the original positive CABAC terminator of every VCL. [Stalled picture receipt](sony-b-au2-picture-rtl.json) · [Source and replay command](../b_au2_picture/README.md)

Run the same command in a fresh work directory with `--gap 3`.
