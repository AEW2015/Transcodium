#!/usr/bin/env bash
# Map and route only. This does not generate or load a bitstream.
set -euo pipefail
: "${RADIANT_ROOT:?Set RADIANT_ROOT to your licensed Radiant installation}"
: "${1:?Usage: map-route.sh IP_DIRECTORY NEW_OUTPUT_DIRECTORY}"
: "${2:?Specify a fresh output directory}"
python3 -B "$(dirname "$0")/stage.py" --ip "$1" --output "$2"
cd "$2"
export FOUNDRY="$RADIANT_ROOT/ispfpga"
export PATH="$RADIANT_ROOT/bin/lin64:$FOUNDRY/bin/lin64:$PATH"
export LD_LIBRARY_PATH="$FOUNDRY/bin/lin64:$RADIANT_ROOT/bin/lin64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
radiantc map.tcl >map.log 2>&1
par -w -t 5 -hos -cores 2 -hsp m certuspro-nx/impl/dual_impl_map.udb routed.udb >par.log 2>&1
timing -dump_cdc -dump_uncovered -sethld -v 30 -u 500 -endpoints 100000 -nperend 1 \
 -sp 9_High-Performance_1.0V -hsp m -rpt routed.twr routed.udb >timing.log 2>&1
drc routed.udb >drc.log 2>&1
echo 'Review routed.twr, drc.log, clock crossings, pinout and uncovered paths before using this design.'
