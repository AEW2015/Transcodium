# P1 BAR completion differential

This Icarus Verilog test compares the fitted P1 link/PIO V2 mailbox with the
completion-capture split. The test checks both PCIe memory-request header
formats over every qword-aligned BAR offset. It covers changing PIO and bulk
read values, stalled and replaced BAR responses, and SG priority and packet
boundaries.

Pass the pinned HDL leaves from the prepared source projects.

```sh
python3 loadouts/hawkeye/tests/p1-bar-completion/run.py \
  "$REFERENCE/hawkeye_native_dma_mailbox.sv" \
  "$CANDIDATE/hawkeye_native_dma_mailbox.sv" \
  "$REFERENCE/rtl/support/native_sg_writer.sv"
```

The test uses a changing external mailbox-read model and compares the actual
legacy SG writer cycle by cycle. Both source projects can use the same
SG-writer input. The test requires Icarus Verilog and runs without Quartus
vendor IP or hardware.
