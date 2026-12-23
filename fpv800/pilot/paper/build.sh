#!/usr/bin/env bash
# Run from the paper folder, either in the workspace or an extracted copy.
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v pdflatex >/dev/null && [[ -f "$HOME/.cache/fpv800-texlive/env.sh" ]];then
    source "$HOME/.cache/fpv800-texlive/env.sh"
fi
command -v pdflatex >/dev/null || { echo 'A pdfLaTeX installation with Latin Modern is required.' >&2; exit 1; }
out=$(mktemp -d)
for pass in 1 2;do
    pdflatex -file-line-error -halt-on-error -interaction=nonstopmode -no-shell-escape -output-directory="$out" main.tex >"$out/run$pass.log" 2>&1 || {
        tail -25 "$out/run$pass.log"
        exit 1
    }
done
if grep -Ei '(^!|Overfull|Undefined control|undefined references|^LaTeX Warning|fancyhdr Warning|Missing character)' "$out/run2.log";then
    echo "See $out/run2.log" >&2
    exit 1
fi
cp "$out/main.pdf" Transcodium-FPV800.pdf
if command -v pdfinfo >/dev/null;then
    pdfinfo Transcodium-FPV800.pdf |grep -E '^(Pages|Page size|File size)'
fi
echo "Build log in $out/run2.log"
