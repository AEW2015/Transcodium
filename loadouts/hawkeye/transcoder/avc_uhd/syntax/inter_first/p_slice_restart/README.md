# Sony AU3 P-picture slice inventory and CABAC restart

The [picture inventory](sony-p-picture-vcl-inventory.json) covers all eight original VCL NALs and all 32,400 macroblocks of the UHD P picture. It records each slice's first macroblock, RBSP and CABAC payload hashes, alignment, initial arithmetic offset, and macroblock types.

| Slice | Macroblocks | Rows | CABAC bytes | Initial offset | First geometry outside the current workers |
| ---: | --- | ---: | ---: | ---: | ---: |
| 0 | 0–3839 | 16 | 23,170 | 161 | |
| 1 | 3840–7919 | 17 | 20,211 | 205 | |
| 2 | 7920–11999 | 17 | 24,846 | 137 | 8674 |
| 3 | 12000–16079 | 17 | 28,145 | 202 | 12119 |
| 4 | 16080–20159 | 17 | 28,401 | 202 | 16088 |
| 5 | 20160–24239 | 17 | 20,101 | 238 | 20169 |
| 6 | 24240–28319 | 17 | 21,520 | 204 | 27093 |
| 7 | 28320–32399 | 17 | 17,947 | 204 | 28538 |

Across the picture, all 529 macroblocks outside the current workers use coded inter luma 4×4. The inventory preserves the exact locations for the next residual integration.

The restart stage consumes the complete first two VCL payloads and the verified initial region of the third on one RTL instance. A new slice event clears the live probability-state history and reloads the source initial QP. It preserves the macroblock's absolute picture coordinates and makes above and above-right neighbors unavailable on the first row of each new slice. The reconstructed picture and the earlier sealed verification stay intact.

The first restart is at MB3840 (picture pixel origin 0,256), with nine CABAC bits, range 510, and offset 205. The second restart is at MB7920 (picture pixel origin 0,528), with nine bits, range 510, and offset 137. The replay compares the initial and final arithmetic states, skip contexts, predictors, residual slots, and reconstructed pixels against native stock traces. MB8674 is the next coded luma 4×4 transform.

Use the original input files and a fresh work directory from the [complete first-slice replay](../p_full_slice/README.md). The proof uses one compiler worker.

```sh
python3 test_sony_p_slice_restart.py "$work/rtl" "$sony_fixture" "$headers" \
  "$initial_native_access_units" "$au0_i420" \
  --ffmpeg-archive "$ffmpeg_8_archive" --ffmpeg "$ffmpeg" --verilator "$verilator"
```

The [restart receipt](sony-p-slice-restart.json) records 8,674 continuous native macroblocks and 3,330,816 exact reconstructed samples per schedule. The second VCL reaches its positive terminator at MB7919, with 161,686 consumed bits, range 317, offset 317, and all 20,211 CABAC bytes accepted. The third VCL prefix ends at MB8673, immediately before the coded luma 4×4 case.

| Verified region | Reference reads per schedule | Gap-zero model cycles | Gap-three model cycles |
| --- | ---: | ---: | ---: |
| First slice inter | 25,814,016 | 55,330,860 | 131,648,930 |
| Second slice inter | 26,820,000 | 57,522,513 | 136,815,210 |
| Third slice prefix | 4,525,504 | 9,773,288 | 23,148,718 |
