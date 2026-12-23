# CertusPro-NX hardware comparison

Open [the report](results/report.html) for the Sol versus Terra results. [The notebook](results/FPV800-duel.executed.ipynb) reruns from the companion JSON tables in the same folder. The notebook uses Python with IPython display support. No FPGA, camera connection or original video is needed to inspect the results.

## Scope

The physical trials use F on-chip and H LPDDR4. Sol and Terra optimized native input conditioning on the host and motion thresholds on the existing FPGA builds. Astra gave both agents advice about fixed-point coefficient selection and spatial activity. Earlier LPDDR5 exploratory code has no role in the results. The [protocol](protocol.md) identifies training and excluded frames. All 98 cases were measured on the board and all 91,020 accepted frame payloads were verified with two independent decoders. The link and presentation clock are modeled.

## Retention

Keep measurements, source code, hardware configuration records and hashes. Discard generated video after verification. The CSV files named `removed-*.csv` record which media was removed and which historical archives were repacked. Historical links to previews and raw streams refer to retired files. The original 16 benchmark sources are separate from the working copies and were rechecked. Earlier simulation logs are records of what was verified at capture time. Checking retired packets again would require a new encode. A separate live camera capture cannot reproduce the same scene exactly.

## Rebuilding from the current workspace

From the parent fpv800 directory, `bash duel/evaluate.sh` detects the retirement record, checks the retained measurements and recalculates the tables and figures. It will not access the board. Run `duel/book.py` with the project's notebook Python environment to execute the report and `duel/check_results.py` to check the retained files. The clock and AXI records, execution receipts, per-picture traces, individual OBU sizes, identifiers and decoder checks remain under evidence. Runner files under runF and runH are pinned records of the hardware experiment. They depend on the original temporary inputs and a separate bench setup.

The results-only archive is portable. It contains the report, executed notebook, figures, the data tables and checksums. The standalone scripts and project-specific build directories remain in the workspace.
