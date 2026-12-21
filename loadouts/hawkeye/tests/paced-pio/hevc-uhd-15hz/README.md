# Fixed UHD HEVC to AV1 BAR0 pace diagnostic

This profile uses persona 11, generation 1, eight closed synthetic GOPs and an eight-second 15 Hz diagnostic run. Its source and fixture pins identify the expected UHD P8 image. The matching archived image produced exact outputs in a serial JTAG replay. The paced UHD BAR0 profile has no physical throughput receipt. [UHD board evidence](../../../../../benchmarks/hawkeye/physical-hevc-av1-uhd-p8-jtag.json)

In a fresh ordinary-user copy, check the source and compile the BAR helper.

```sh
python3 -IB prepare_host.py 828d08999d4ab93a74c39dc960057341704ba1d5f6404622818cfdc7d72f5a86
```

The fixed producer expects the prepared package under `/root/hawkeye-hevc-uhd-pio15` on a correctly configured host. A bench administrator can run the reviewed command with the expected SOF loaded. The producer locks the endpoint, verifies every frame and restores the starting PCIe memory-decode state.

```sh
python3 -IB /root/hawkeye-hevc-uhd-pio15/paced_bar0.py --seconds 8 > capture-8s.tar
```

Score the archive offline with the [HEVC PIO collector](../../../transcoder/bench/hevc_pio_capture.py). Supply the exact SOF with its preparation receipt and the restored UHD baseline receipt from [the wider HEVC JTAG run](../../../../../benchmarks/hawkeye/physical-hevc-wide-jtag.json).

```sh
python3 "$REPO/loadouts/hawkeye/transcoder/bench/hevc_pio_capture.py" \
  capture-8s.tar "$FIXTURE_DIRECTORY" "$SOF" "$BASELINE_RECEIPT" "$NEW_REPORT_DIRECTORY" --seconds 8
```
