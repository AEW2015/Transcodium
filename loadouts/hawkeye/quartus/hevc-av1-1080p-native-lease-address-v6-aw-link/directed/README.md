# P2 AW and link admission tests

Prepare the residual PCIe predecessor and the AW and link candidate with the same asset directory. Pass the two prepared projects and a new test output directory to the verifier. The tests compare the native AXI and DDR command cycles and the visible HIP packet and issue cycles.

```sh
python3 verify.py "$P2_RESIDUAL_PROJECT" "$P2_AW_LINK_PROJECT" "$OUTPUT_DIRECTORY"
```

The matching routed build and its named timing checks are recorded in the fit receipt. [Exact routed timing](../../../../../benchmarks/hawkeye/hevc-av1-1080-native-lease-address-v6-aw-link-fit.json)
