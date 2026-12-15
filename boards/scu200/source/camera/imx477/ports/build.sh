#!/usr/bin/env bash
# Build only, no JTAG or driver operations.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
camera=$(dirname "$here")
source_root=${SCU200_TRANSCODE_SOURCE:-$(realpath "$camera/../..")}
mode=${1:-paired-fast}
store=${2:-bram192}
stage=${3:-route}
tiles=${4:-1}
profile=${5:-quality90g30}
fabric=${6:-split}
window=${7:-1}
export SCU200_AV1_FIXED_ASSETS=${SCU200_AV1_FIXED_ASSETS:-"$source_root/work/av1-full-picture/xsim"}
for asset in generated_dct.sv fixed-cdfs.hex; do
    if [[ ! -f "$SCU200_AV1_FIXED_ASSETS/$asset" ]]; then
        echo "Missing $asset. See ports/su65/README.md for SCU200_AV1_FIXED_ASSETS." >&2
        exit 2
    fi
done
if (( $# > 7 )); then echo "Too many arguments" >&2; exit 2; fi
base="$camera/build/ports"
mkdir -p "$base"
out=$(mktemp -d "$base/candidate.XXXXXXXX")
echo "Candidate $out"
args=("$out" --mode "$mode" --stage "$stage" --store "$store" --tiles "$tiles" --dct "$profile" --fabric "$fabric")
if [[ -n ${SCU200_CAM5_SOURCE:-} ]]; then args+=(--source "$SCU200_CAM5_SOURCE"); fi
python3 -B "$here/prepare.py" "${args[@]}" --read-window "$window"
export FPGA_HOST_NETWORK=${FPGA_HOST_NETWORK:-0} SCU200_PCIE_GEN=3 SCU200_PCIE_BOARD_XDC="$out/pcie-only.xdc"
export SCU200_AV1_CAMERA_MODE=$mode
if [[ $mode == paired-pattern ]]; then export SCU200_AV1_CAMERA_MODE=paired-overlap; fi
unset SCU200_IMX477_SOURCE SCU200_IMX477_RESUME SCU200_INCREMENTAL_DCP
if [[ $mode != replay ]]; then export SCU200_IMX477_SOURCE="$out/camera"; fi
export SCU200_AV1_QINDEX=80 SCU200_AV1_FULL_CODEC_MHZ=187.5 SCU200_AV1_PARALLEL_TILES=1
export SCU200_AV1_WINDOW_MEMORY=1 SCU200_AV1_PACKED_ROWS=1 SCU200_AV1_DUAL_SOURCE=1 SCU200_AV1_OVERLAP_INTER_PLANES=1
export SCU200_AV1_TILE_ADDRESS_WIDTH=17 SCU200_AV1_ENTROPY_FAST_PATH=1 SCU200_AV1_ENTROPY_COMMIT_RETIRE=1
export SCU200_AV1_SIGN_RECORD_REUSE=1 SCU200_AV1_COEFF_BLOCK_SLOTS=8
export SCU200_VIVADO_JOBS=${SCU200_VIVADO_JOBS:-2} SCU200_VIVADO_CPUS=${SCU200_VIVADO_CPUS:-8}
export SCU200_VIVADO_MEMORY_GIB=${SCU200_VIVADO_MEMORY_GIB:-16}
printf '%s %s %s %s %s %s %s\n' "$mode" "$store" "$stage" "$tiles" "$profile" "$fabric" "$window" > "$out/profile.txt"
(
    cd "$out"
    paths=(rtl vivado pcie-only.xdc)
    if [[ -d camera ]]; then paths+=(camera); fi
    find "${paths[@]}" -type f -print0 | sort -z | xargs -0 sha256sum > source.sha256
    sha256sum "$SCU200_AV1_FIXED_ASSETS"/{generated_dct.sv,fixed-cdfs.hex} >> source.sha256
)
run_stage=$stage
if [[ $stage == synth ]]; then run_stage=route; fi
status=0
bash "$out/vivado/run.sh" prores "$run_stage" prores-av1-full || status=$?
if [[ $stage != wire ]]; then
    folders=("$out"/work/vivado-prores.*/codec)
    folder=${folders[0]}
    report="$folder/hierarchy.rpt"
    if [[ $stage == synth ]]; then report="$folder/synthesis_hierarchy.rpt"; fi
    if [[ -f $report ]]; then
        python3 -B "$here/budget.py" "$report" --json "$out/resources.json"
    elif (( status == 0 )); then
        echo "Missing utilization report" >&2
        exit 1
    fi
    if [[ $stage == route && $status == 0 ]]; then
        files=(codec_shell.pdi)
        if [[ $mode != replay ]]; then files+=(codec_shell.ltx); fi
        (cd "$folder" && sha256sum "${files[@]}" > codec_shell.sha256)
        if [[ -n ${SCU200_BUDGET_TARGET:-} ]]; then
            python3 -B "$here/budget.py" "$report" --target "$SCU200_BUDGET_TARGET"
        fi
    fi
fi
exit "$status"
