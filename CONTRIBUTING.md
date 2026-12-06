# Contributing

Start with a board and a loadout. Describe which codec tools, frame formats, rates, stream counts, latency, bitrate and power the change targets. Separate common contracts and tests from device-specific implementations. Include the required tool version and relevant vendor IP versions.

- Supply a fixed-point model or an independent software oracle. Include directed vectors, boundary sizes, malformed packets, reset and abort, and randomized backpressure when relevant.
- For encoder work, stock-decode the hardware bytes and compare with the encoder's reconstruction. Compare those reconstructed pictures with the source in a separate quality test at matched achieved bitrate.
- Label each result as modeled, simulated, synthesized, routed out of context, integrated routed, or hardware measured. Include clocks, resource units, setup and hold, tool and source revisions, input hashes, operating mode, and the evidence or reproduction command.
- Keep a holdout corpus and report per-stream cadence and latency. Document file and test-vector provenance and any rights needed to redistribute them.
- Submit focused changes. Keep generated projects and configuration images in an appropriate artifact store. Track the reviewed source and constraints needed to rebuild, and respect licensing terms for submodules and vendor IP.

AI-assisted changes use the same checks as other contributions. Treat generated RTL, constraints and reports as candidates until independent simulation, timing, and board evidence support the claim.
