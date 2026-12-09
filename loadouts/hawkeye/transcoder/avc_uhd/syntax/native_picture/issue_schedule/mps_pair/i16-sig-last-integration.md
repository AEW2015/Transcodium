# I16 SIG and LAST pair integration

The Sony I16 hot-context profile has two 29-entry banks, each holding the six-bit state and one MPS bit. The staged wrapper still reads `context_bank[512]` on the generic registered lookup and sends both mirrors a copy of its single writeback. The isolated pair leaf needs independent writes to the two local banks. For an opt-in paired profile, give the SIG bank authoritative ownership of 105–133 and the LAST bank ownership of 166–194. Route all lookups and updates for these ranges through the corresponding local bank, including single-bin fallback and the slow lookup. The existing `context_bank` retains the other addresses. Keep the current per-slice validity clear and ROM initialization of cold entries. A warm pair can write both banks without a second port or a write queue in the shared bank.

## Map owner handshake

- Admit a candidate only for an accepted regular request from the I16 luma DC or AC map. The selected SIG context supplies the current position. LAST for that position is exactly `SIG + 61` in both categories. The request still has the normal single-bin handshake. A cold context, ineligible phase or unavailable pair slot uses the existing serial path. A same-edge older response to either index supplies its retiring update ahead of the stored bank value.
- Set the pair response flag only when the first decoded symbol is SIG=1, it is an unshifted MPS and the second regular result exists. Return the current SIG result and LAST as two qualified bits through `avc_i_row_cross_entropy` → `avc_cabac_i16_macroblock420` → the selected `avc_cabac_i16_luma_dc` or `avc_cabac_i16_luma_ac` → `avc_cabac_i16_dc_map`, passing through `avc_cabac_i16_ac_map` for AC. Gate it with the same map response acceptance and owner as the existing bin. Keep the normal response fields and hold the paired response fields with them under backpressure.
- Apply SIG once at the current position, then resolve LAST in the same map transition. LAST=1 completes the block at that position. LAST=0 uses the prepared next-position SIG branch. At the final explicit position, LAST=0 also sets the inferred terminal coefficient and increments the nonzero count by two in total. Suppress the prepared current-position LAST request when the paired response is accepted. Keep the existing prepared successor and request-hold behavior for every serial response.
- Commit both adapted states on the paired response retirement edge, with one write per bank. In serial order SIG is the older update and LAST is the newer update. Their indices differ in this profile. Retain LAST in the one-entry recent-context cache or invalidate the entry. Give both retiring writes priority over any matching read for a same-edge replacement. A stalled or errored response commits neither state and neither result publishes a coefficient block early.

## Arithmetic and reservoir credits

Reserve the existing command-to-response slot for the whole pair. No conflicting serial command can enter arithmetic while its raw interval or response is outstanding. The first MPS consumes zero source bits. Register the chosen raw second range and offset along with both context updates and the response tag. The existing bounded-window renormalization stage then takes exactly `renorm_shifts(raw_range)` oldest bits from the reservoir on one edge, only when `window_count` covers the shift count. A raw normalized second result consumes zero bits and can immediately populate the response slot. A pending raw result waits in renormalization when bits are missing and uses the existing source wait and exhaustion handling. The shift, offset assembly and FIFO arithmetic stay downstream of the raw result register.

Use the staged successor addresses to prepare the two local bank reads ahead of issue. Where predecessor timing permits, prepare and register the second context's four LPS widths with that request identity before the current range is available. Forward an older same-edge write before preparing those widths, or use the serial path if the prepared context is stale. The arithmetic clock computes the first updated range and the four MPS comparisons in parallel, selects the quadrant and registers the raw result. The raw-result register is the cut between range selection and reservoir normalization. Keep the new selector out of the variable shift and refill path. Measure the useful preparation overlap against the existing same-edge turnover. An extra unhidden preparation clock can consume the cycle saved by pairing.

The source trace identifies 112,584 disjoint I16 SIG→LAST candidates with a first MPS requiring zero bits. Both contexts are warm in 112,581 cases. The second result also needs zero bits in 88,723 of those warm cases. The remaining 23,858 require one to six bits in this clip. These counts assume a same-position request and use the serial source trace. Compare full VCL4 pixels, 4,080 macroblock boundaries, consumed bits and positive termination after integration, and separately count cold misses, pair admission, renormalization waits, retirement stalls and measured cycle savings. Fitted area and timing remain open. [I16 context and bit-credit census](sony-au0-vcl4-i16-pair-credits.json)

```sh
nice -n 17 python3 profile_i16_pair_credits.py \
  "$NATIVE_AU0_WORK/private-picture-vectors.txt" "$PRIVATE_FFMPEG_REFERENCE/src"
```

## Normalized-pair staging

`stage_i16_pair_map.py` generates the five exact native I16 map and owner sources. `i16_pair_map_tb.sv` exercises both DC and AC through the serial fallback and stalled successor, a paired signaled LAST, the inferred terminal coefficient, held outputs, malformed pairs, arithmetic errors and reset. It passed in 4.46 seconds at 258,996 KiB peak build memory.

```sh
python3 -B stage_i16_pair_map.py "$PAIR_MAP_STAGE" "${CHROMA_ELASTIC_SOURCE_ROOTS[@]}"
ionice -c3 nice -n 17 "$VERILATOR" --binary --timing -O0 --Wall -Wno-PINCONNECTEMPTY -j 1 \
  --top-module i16_pair_map_tb --Mdir "$PAIR_MAP_STAGE/obj" \
  "$PAIR_MAP_STAGE/avc_cabac_i16_dc_map.sv" i16_pair_map_tb.sv
"$PAIR_MAP_STAGE/obj/Vi16_pair_map_tb"
```

`stage_i16_pair_normalized.py` binds the exact arithmetic wrapper, entropy scheduler, bank and residual bridge. It admits a pair only on same-edge warm I16 SIG requests and keeps the single-bin path for a first LPS, SIG=0, a cold context or any second result requiring renormalization. The dual bank writes the prior SIG and LAST once on retirement. It forwards the newer LAST to the generic read and the bridge's recent-context path. The normalized derivative uses the current response slot and consumes zero source bits for admitted pairs. The monitor tracks both the physical pair issue and retirement and counts both logical arithmetic decisions. This source shape places a combinational range selector before the response register. Fitted timing is open. [Joined reproduction](../../header_lookahead/README.md)

The paired monitor checks both adaptations, the signs, the range, and the offset against two serial CABAC decisions computed independently in `au0_i16_pair_verify.sv`. It retains expected results during a response stall and requires the two updates to retire under the same request identity. The map monitor keeps a separate reference to the LAST writes omitted from the existing single-port generic bank. It checks the second arithmetic operand and every generic lookup that aliases those entries. The existing replay still checks the original stock bytes and every macroblock's CABAC checkpoint.

The first integrated attempt stopped at LAST context 181 because the original scoreboard compared the updated local bank against the old single-port copy. The revised scoreboard models both retirement writes independently and rechecks the generic lookup path. The full exact stalled slice passed with both scoreboards and accounted for all **88,723** normalized pairs. [Measured native replay](../../header_lookahead/sony-au0-header-lookahead-i16-pair-vcl4.json)
