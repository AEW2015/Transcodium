#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
arch=$1
case $arch in
  G|H) sim="E/ddr/matched/build/shared-$arch/obj/Vprobe" ;;
  J) sim="J/verify/build/obj/Vprobe" ;;
  K) sim="J/ddr/build/obj/Vprobe" ;;
  E|F) sim="$arch/verify/build/obj_dir/Vprobe" ;;
  *) exit 1 ;;
esac
shift
exec nice -n 9 "$py" -B E/bench/simulate.py "$arch" "$sim" "$@"
