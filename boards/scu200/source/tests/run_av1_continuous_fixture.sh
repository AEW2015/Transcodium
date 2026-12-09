#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
movie=$(realpath -e -- "${1:?Supply the progressive UHD ProRes movie}")
packets=$(realpath -e -- "${2:?Supply the verified three-picture ProRes input fixture}")
assets=$(realpath -e -- "${3:?Supply the verified full-picture Q96 simulation assets}")
frames=${4:-120}
tiles=${SCU200_AV1_TILE_COUNT:-2}
[[ $tiles == 2 || $tiles == 4 ]]
libaom_source=$(realpath -e -- "${SCU200_LIBAOM_SOURCE:?Supply the pinned libaom source directory}")
libaom_build=$(realpath -e -- "${SCU200_LIBAOM_BUILD:?Supply the matching libaom build directory}")

mkdir -p "$root/work"
out=${SCU200_AV1_CONTINUOUS_OUT:-$(mktemp -d "$root/work/av1-continuous.XXXXXX")}
mkdir -p "$out"
cd "$out"
echo "Continuous AV1 fixture output directory $(pwd)"
export PYTHONDONTWRITEBYTECODE=1

probe_header=()
if [[ -n ${SCU200_LIBAOM_PROBE_INCLUDE:-} ]]; then
    probe_header=(-I "$SCU200_LIBAOM_PROBE_INCLUDE")
fi
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -I "$libaom_source" -I "$libaom_build" "${probe_header[@]}" \
    "$root/tests/prores_reference_oracle.c" "$libaom_build/libaom.a" -lm -pthread -o reference_oracle

python3 "$root/tests/prepare_prores_quality.py" "$movie" fixture --frames "$frames"
./reference_oracle 96 --fixed-tile fixture fixture/reference.i420 1088 "$frames" "$tiles" | tee fixture/oracle.log
python3 "$root/tests/package_av1_continuous.py" fixture "$assets" "$packets" --tile-count "$tiles"
python3 "$root/vivado/generate_av1_dct.py" "$libaom_source" fixture/generated_dct.sv
for decoder in libdav1d libaom-av1; do
    ffmpeg -nostdin -hide_banner -loglevel error -xerror -threads 2 -c:v "$decoder" \
        -f ivf -i fixture/reference.ivf -map 0:v:0 -pix_fmt yuv420p -threads 2 -f rawvideo - |
        cmp fixture/tile-recon.i420 -
    printf 'AV1_CONTINUOUS_STOCK_DECODE_PASS frames=%s decoder=%s\n' "$frames" "$decoder"
done
