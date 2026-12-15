#!/usr/bin/env bash
# The reduced camera and host replay both target SCU200 Rev B.
set -euo pipefail
camera=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
stage=${1:-wire}
case "$stage" in wire|synth|route) ;; *) echo "Expected wire, synth or route" >&2; exit 2 ;; esac
case "${2:-camera}" in
    camera) mode=paired-fast; window=1 ;;
    replay) mode=replay; window=4 ;;
    *) echo "Expected camera or replay" >&2; exit 2 ;;
esac
if (( $# > 2 )); then echo "Usage: $0 [wire|synth|route] [camera|replay]" >&2; exit 2; fi
export SCU200_BUDGET_TARGET=SU65P
exec bash "$camera/ports/build.sh" "$mode" bram192 "$stage" 1 quality90g30 split "$window"
