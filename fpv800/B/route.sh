#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
build/staged/fpga/route.sh "build/${1:-map2}" "build/${2:-route2}" --seed "${3:-5}" --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
