# ProRes to AV1 40 Hz host replay

The host scripts package and verify the held-out and high-detail fixtures and decode the binary scheduler journal into the paced trace format. The farm scripts verify the exact SOF, Fitter and five TimeQuest checks before preparing a fixed-profile installer. The matching Linux source is the `stretch40` [native module profile](../../transcoder/bench/native_dma/profiles/README.md). [High-detail RTL evidence](../../../../benchmarks/hawkeye/prores-av1-1080-native-40hz-72-rtl.json)

Run the transport and installer checks with mocks.

```sh
python3 -B farm/test_stretch40_farm.py
```

Set `HAWKEYE_STRETCH40_ARCHIVE` to the original `hawkeye-bench` archive directory to include the three tests that verify exact saved firmware and captures. Those tests use `native-two-slot-paced/final-module` and `native-two-slot-paced-stretch40-v1` under the same archive directory. The camera media and captured binaries are supplied locally.

Use the held-out fixture directory and the saved 40 Hz and 32 Hz scheduler captures to rerun the mutation checks on captured timestamps and bytes.

```sh
python3 -B host/check_stretch_rejections.py "$FIXTURE" "$CAPTURE_40" "$TRACE_40" "$CAPTURE_32"
```

The full 40 Hz board cadence and native DMA still await a timing-qualified image. The [hardware acceptance checklist](../../../../docs/hawkeye-hardware-demo-plan.md#pass-criteria-and-demo-evidence) defines the physical run.
