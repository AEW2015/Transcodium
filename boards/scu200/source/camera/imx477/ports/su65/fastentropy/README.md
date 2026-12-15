# Fast single-column entropy coding

Stage the SU65P compact entropy and wide worker first. Run
`python3 -B ports/su65/fastentropy/apply.py STAGED_ROOT` on that private
tree. The real-time profile already includes this step. To additionally
optimize blocks whose last nonzero coefficient is DC, H1 or V1, run
`python3 -B ports/su65/fastentropy/ac.py STAGED_ROOT` once afterwards.
Both variants preserve all incoming levels, including higher frequencies.

## Design

Two descending Q80 CDF values fit alongside a six-bit count in one
36-bit word. Both values are strictly below 32,768. The 32,768 starting
bound remains explicit, and the terminal zero is implicit. The adaptation
rate and target are unchanged. The count is replicated in every pair,
so each pair can adapt independently. A single 1,024 × 36 RAM holds 375
seed words in the lower half and mutable contexts in the upper half.
The last update commits during the hold state before a new symbol can
read the same address. The registered original bounds stay stable under
writer backpressure.

The fixed partition and mode addresses 512–543 each emit one invariant
symbol in this profile. Pairs above that symbol have no effect on any
observable bound and are skipped. All coefficient contexts update every
pair. Extending mode selection would require revisiting this optimization.

The token generator accepts each row whose only possible nonzero entry
is column zero in one clock when in LOAD. It masks stale entries from
earlier blocks if later rows contain other coefficients. DC-only blocks
bypass the five-neighbor scan. The final accepted token retires the plane.
The optional AC overlay also accepts DC and H1 together and keeps V1 in a
register. For end-of-block positions 1–3 it computes the DC range context
from the two capped AC magnitudes, and uses the full scan otherwise. It
declares no additional memory. Verify physical allocation and timing with
the integrated synthesis and route reports.

## Standalone check

From the camera project root, run `ports/su65/fastentropy/check.sh`. An
optional first argument selects an unmodified single-column BRAM192
candidate instead of staging a fresh one. The test uses local Icarus,
the checked cam5 Q80 seeds and temporary RTL copies. It compares the
original, compact, fast and optional AC variants at each symbol, both
arithmetic bounds and each output byte. The original dense test inserts
gaps into the coefficient rows. The cadence test supplies consecutive
rows and asserts immediate acceptance of eligible rows. Both tests also
exercise writer stalls and reseeding without reset.

Icarus 12 passed both tests. Across 928 coding blocks, 95,993 symbols and
9,723 encoded tile bytes matched. The cadence test clock counts below are
means per 16×16 luma coding block including both chroma planes, measured
over 64 blocks per group. Each pair gives key and inter clocks. These
exclude the transform worker, memory traffic, seed loading, packet
assembly and PCIe. They cannot establish end-to-end frame rate.

| Quantized levels | Compact | Fast | Fast with AC |
| --- | ---: | ---: | ---: |
| All zero | 75.9 / 80.9 | 51.5 / 67.4 | 51.5 / 67.4 |
| DC ±1 | 170.3 / 172.2 | 94.4 / 110.3 | 94.4 / 110.3 |
| DC ±3 | 188.6 / 190.6 | 106.7 / 122.6 | 106.7 / 122.6 |
| Mixed DC magnitudes | 358.5 / 360.5 | 265.0 / 281.2 | 265.0 / 281.2 |
| Sparse AC through scan position 33 | 1648.2 / 1649.8 | 1528.9 / 1544.2 | 1514.4 / 1529.7 |
| DC, H1 and V1 all ±1 | 315.5 / 317.9 | 238.2 / 254.5 | 157.0 / 173.3 |
| Mixed DC, H1 and V1 including signed extremes | 532.9 / 535.9 | 442.3 / 459.0 | 393.4 / 409.5 |

The dense trace SHA-256 was
`fdae4607d57f2c508304df9be18313825396572355f2ecf15513ace16194137b`.
The cadence trace SHA-256 was
`41c5e91b1b5e1247cf123b5ad8109dc30bec67b45595009fe17a77fb952ef61b`.
