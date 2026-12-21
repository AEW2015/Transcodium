# Four AV1 Outputs on One CertusPro-NX FPGA

[Read the precompiled paper](CertusPro-AV1.pdf) or edit [main.tex](main.tex). This technical report uses the IEEEtran conference class. Transcodium is the project byline.

From the repository root run the following command with TeX Live, pdfLaTeX and the IEEEtran class installed.

    ./paper/build.sh

The script runs pdfLaTeX twice and writes the rebuilt report to build/paper/CertusPro-AV1.pdf. The tracked copy stays unchanged. The bibliography is inline. The four vector PDF figures are inputs to the paper. To use an online editor, import main.tex and the four figure files together and select pdfLaTeX.

The optional architecture drawing source is in diagram/architecture.js. Regenerate it with GJS, Cairo, librsvg, DejaVu Sans and Poppler installed.

    mkdir -p build/diagram
    gjs paper/diagram/architecture.js build/diagram/architecture

The paper discusses additional experiments. The provided hardware sources correspond to the Z design. The original benchmark captures, logs, measurement tables and comparison films are excluded from this checkout.
