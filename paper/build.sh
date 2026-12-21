#!/usr/bin/env bash
# Keep intermediate files and rebuilt PDFs out of the paper source directory.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../build/paper
out=$(mktemp -d ../build/paper/rebuild.XXXXXX)
for pass in 1 2; do
    if ! pdflatex -no-shell-escape -interaction=nonstopmode -file-line-error -halt-on-error \
        -output-directory="$out" main.tex > "$out/pass$pass.log"; then
        tail -30 "$out/pass$pass.log" >&2
        exit 1
    fi
done
if grep -Ei 'undefined references|citation .* undefined|reference .* undefined|multiply defined|Overfull' "$out/main.log"; then
    exit 1
fi
cp "$out/main.pdf" ../build/paper/CertusPro-AV1.pdf
echo 'Built build/paper/CertusPro-AV1.pdf'
