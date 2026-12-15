#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
root=$(realpath -e "${1:?supply a staged stream source directory}")
part=${2:-xcsu200p-sbva1024-2-e}
vivado=${VIVADO:-vivado}
vivado=$(command -v "$vivado") || { echo "Set VIVADO to a Vivado executable" >&2; exit 2; }
vivado=$(realpath -e "$vivado")
work=$(mktemp -d "$root/ooc.XXXXXXXX")
echo "Standalone implementation $work"
cd "$work"
"$vivado" -mode batch -notrace -nojournal -log vivado.log -source "$here/ooc.tcl" -tclargs "$part"
