#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v pdflatex >/dev/null && [[ -f "$HOME/.cache/fpv800-texlive/ieee-env.sh" ]]; then
    source "$HOME/.cache/fpv800-texlive/ieee-env.sh"
fi
command -v pdflatex >/dev/null || { echo 'Install pdfLaTeX, IEEEtran and the recommended fonts.' >&2; exit 1; }
out=$(mktemp -d)
for pass in 1 2 3; do
    pdflatex -no-shell-escape -halt-on-error -file-line-error -interaction=nonstopmode \
        -output-directory="$out" main.tex >"$out/pass$pass.log" 2>&1 || {
        tail -22 "$out/pass$pass.log"
        exit 1
    }
done
if grep -E '(^!|Overfull|LaTeX Warning|undefined references|multiply defined|Missing character|LaTeX Font Warning|Package hyperref Warning)' "$out/pass3.log"; then
    echo "Review $out/pass3.log" >&2
    exit 1
fi
cp "$out/main.pdf" Transcodium-FPV800-IEEE.pdf
echo "Built Transcodium-FPV800-IEEE.pdf using IEEEtran. Log in $out/pass3.log"

