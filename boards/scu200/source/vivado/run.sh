#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
profile=${1:?Usage: vivado/run.sh hevc|prores wire|route [variant]}
stage=${2:?Specify wire or route}
variant=${3:-}
jobs=${SCU200_VIVADO_JOBS:-1}
cpus=${SCU200_VIVADO_CPUS:-4}
memory_gib=${SCU200_VIVADO_MEMORY_GIB:-12}
[[ $profile == hevc || $profile == prores ]]
[[ $stage == wire || $stage == route ]]
[[ $# -le 3 && ( -z $variant || $variant == avc-selftest ||
    ( $profile == prores && ( $variant == av1-replay || $variant == av1-replay-dma4 || $variant == prores-av1-fixed || $variant == prores-av1-full ||
        $variant == prores-quality-diag || $variant == prores-avc-pcm-viewport ||
        $variant == prores-avc-full-intra || $variant == prores-avc-full-pcm ||
        $variant == prores-hevc-full-pcm || $variant == prores-hevc-full-pcm-wide || $variant == prores-hevc-main-viewport ||
        $variant == prores-reread16 || $variant == prores-stripe || $variant == prores-stripe3 ||
        $variant == prores-stripe-wide || $variant == prores-stripe-dual ||
        $variant == prores-stripe-dual-dma || $variant == prores-stripe-dual-striped ||
        $variant == prores-stripe-four ) ) ) ]]
[[ $jobs =~ ^[1-9][0-9]*$ && $cpus =~ ^[1-9][0-9]*$ && $memory_gib =~ ^[1-9][0-9]*$ ]]
pcie_gen=${SCU200_PCIE_GEN:-4}
camera_quality_mode=${SCU200_AV1_CAMERA_MODE:-live}
case "$camera_quality_mode" in
    live) ;;
    paired|paired-fast|paired-wide|paired-overlap) [[ $variant == prores-av1-full && -n ${SCU200_IMX477_SOURCE:-} ]] ;;
    replay) [[ $variant == prores-av1-full && -z ${SCU200_IMX477_SOURCE:-} ]] ;;
    *) echo 'SCU200_AV1_CAMERA_MODE must be live, paired, paired-fast, paired-wide, paired-overlap, or replay' >&2; exit 2 ;;
esac
if [[ $pcie_gen != 4 && ! ( $pcie_gen == 3 && $variant == prores-av1-full &&
    ( -n ${SCU200_IMX477_SOURCE:-} || $camera_quality_mode == replay ) ) ]]; then
    echo 'SCU200_PCIE_GEN must be 4, or 3 for a camera AV1 image' >&2
    exit 2
fi
vivado=$(realpath -e -- "${VIVADO_HOST_PATH:?Set VIVADO_HOST_PATH to Vivado 2026.2}")
board_xdc=$(realpath -e -- "${SCU200_PCIE_BOARD_XDC:?Set SCU200_PCIE_BOARD_XDC to the authorized Rev B endpoint XDC}")
suite=$(dirname -- "$vivado")
mkdir -p "$root/work"
resume=${SCU200_IMX477_RESUME:-}
if [[ -n $resume ]]; then
    [[ -n ${SCU200_IMX477_SOURCE:-} && $variant == prores-av1-full && $stage == route ]]
    out=$(realpath -e -- "$resume")
    [[ $out == "$root"/work/vivado-prores.* && -s $out/codec/project/platform_codec_shell.xpr ]]
else
    out=$(mktemp -d "$root/work/vivado-$profile.XXXXXX")
fi
printf 'Build directory %s\n' "$out"
license_args=()
network=none
if [[ -n ${VIVADO_LICENSE_PATH:-} ]]; then
    license=$(realpath -e -- "$VIVADO_LICENSE_PATH")
    [[ -f $license ]]
    license_args+=(--mount "type=bind,src=$license,dst=/run/vivado.lic,readonly"
        --env XILINXD_LICENSE_FILE=/run/vivado.lic)
elif [[ -n ${XILINXD_LICENSE_FILE:-} ]]; then
    license_args+=(--env XILINXD_LICENSE_FILE)
fi
fixed_assets=()
if [[ $variant == prores-av1-fixed || $variant == prores-av1-full ]]; then
    assets=$(realpath -e -- "${SCU200_AV1_FIXED_ASSETS:?Set to the output directory from tests/run_av1_fixed_picture.sh}")
    [[ -s $assets/fixed-cdfs.hex && -s $assets/generated_dct.sv ]]
    fixed_assets+=(--mount "type=bind,src=$assets,dst=/av1-fixed,readonly")
fi
ip_cache_args=()
if [[ -n ${SCU200_VIVADO_IP_CACHE:-} ]]; then
    ip_cache=$(realpath -e -- "$SCU200_VIVADO_IP_CACHE")
    [[ -d $ip_cache && -w $ip_cache ]]
    ip_cache_args+=(--mount "type=bind,src=$ip_cache,dst=/vendor-ip-cache" --env SCU200_VENDOR_IP_CACHE=/vendor-ip-cache)
fi
implementation_args=()
if [[ -n ${SCU200_VIVADO_IMPL_STRATEGY:-} ]]; then
    [[ $stage == route ]]
    implementation_args+=(--env SCU200_VIVADO_IMPL_STRATEGY)
fi
if [[ -n ${SCU200_INCREMENTAL_DCP:-} ]]; then
    reference=$(realpath -e -- "$SCU200_INCREMENTAL_DCP")
    [[ $stage == route && -f $reference ]]
    implementation_args+=(--mount "type=bind,src=$reference,dst=/incremental-reference.dcp,readonly"
        --env SCU200_INCREMENTAL_DCP=/incremental-reference.dcp)
fi
if [[ $variant == prores-av1-full ]]; then
    fixed_assets+=(--env "SCU200_AV1_CAMERA_MODE=$camera_quality_mode")
    if [[ -n ${SCU200_IMX477_SOURCE:-} ]]; then
        camera_source=$(realpath -e -- "$SCU200_IMX477_SOURCE")
        [[ -f $camera_source/camera-ip.tcl && -f $camera_source/camera-io.xdc ]]
        fixed_assets+=(--mount "type=bind,src=$camera_source,dst=/camera-source,readonly"
            --env SCU200_IMX477_SOURCE=/camera-source)
    fi
    codec_mhz=${SCU200_AV1_FULL_CODEC_MHZ:-200}
    if [[ $codec_mhz != 175 && $codec_mhz != 187.5 && $codec_mhz != 200 ]]; then
        echo 'SCU200_AV1_FULL_CODEC_MHZ must be 175, 187.5, or 200' >&2
        exit 2
    fi
    parallel_tiles=${SCU200_AV1_PARALLEL_TILES:-0}
    window_memory=${SCU200_AV1_WINDOW_MEMORY:-0}
    packed_rows=${SCU200_AV1_PACKED_ROWS:-0}
    dual_source=${SCU200_AV1_DUAL_SOURCE:-0}
    inter_planes=${SCU200_AV1_OVERLAP_INTER_PLANES:-0}
    entropy_fast_path=${SCU200_AV1_ENTROPY_FAST_PATH:-0}
    entropy_commit_retire=${SCU200_AV1_ENTROPY_COMMIT_RETIRE:-0}
    reuse_sign_records=${SCU200_AV1_SIGN_RECORD_REUSE:-0}
    retime_prores_word=${SCU200_AV1_RETIME_PRORES_WORD:-0}
    tile_address_width=${SCU200_AV1_TILE_ADDRESS_WIDTH:-16}
    coeff_block_slots=${SCU200_AV1_COEFF_BLOCK_SLOTS:-2}
    av1_qindex=${SCU200_AV1_QINDEX:-96}
    if [[ $av1_qindex != 80 && $av1_qindex != 88 && $av1_qindex != 96 ]]; then
        echo 'SCU200_AV1_QINDEX must be 80, 88, or 96' >&2
        exit 2
    fi
    [[ $parallel_tiles == 0 || $parallel_tiles == 1 ]]
    [[ $window_memory == 0 || $window_memory == 1 ]]
    [[ $packed_rows == 0 || ( $packed_rows == 1 && $window_memory == 1 ) ]]
    [[ $dual_source == 0 || ( $dual_source == 1 && $packed_rows == 1 ) ]]
    [[ $inter_planes == 0 || ( $inter_planes == 1 && $parallel_tiles == 1 && $packed_rows == 1 ) ]]
    [[ $entropy_fast_path == 0 || $entropy_fast_path == 1 ]]
    [[ $entropy_commit_retire == 0 || $entropy_commit_retire == 1 ]]
    [[ $reuse_sign_records == 0 || $reuse_sign_records == 1 ]]
    [[ $retime_prores_word == 0 || $retime_prores_word == 1 ]]
    [[ $tile_address_width == 16 || $tile_address_width == 17 ]]
    [[ $coeff_block_slots == 2 || ( $coeff_block_slots == 8 && $parallel_tiles == 1 ) ]]
    fixed_assets+=(--env "SCU200_AV1_FULL_CODEC_MHZ=$codec_mhz"
        --env "SCU200_AV1_PARALLEL_TILES=$parallel_tiles" --env "SCU200_AV1_WINDOW_MEMORY=$window_memory"
        --env "SCU200_AV1_PACKED_ROWS=$packed_rows" --env "SCU200_AV1_DUAL_SOURCE=$dual_source"
        --env "SCU200_AV1_TILE_ADDRESS_WIDTH=$tile_address_width" --env "SCU200_AV1_OVERLAP_INTER_PLANES=$inter_planes"
        --env "SCU200_AV1_ENTROPY_FAST_PATH=$entropy_fast_path" \
        --env "SCU200_AV1_ENTROPY_COMMIT_RETIRE=$entropy_commit_retire" \
        --env "SCU200_AV1_SIGN_RECORD_REUSE=$reuse_sign_records" \
        --env "SCU200_AV1_COEFF_BLOCK_SLOTS=$coeff_block_slots" --env "SCU200_AV1_QINDEX=$av1_qindex" \
        --env "SCU200_AV1_RETIME_PRORES_WORD=$retime_prores_word")
fi
if [[ ${FPGA_HOST_NETWORK:-0} == 1 ]]; then
    network=host
fi
docker run --rm --network "$network" "${license_args[@]}" "${fixed_assets[@]}" "${ip_cache_args[@]}" "${implementation_args[@]}" --memory "${memory_gib}g" \
    --memory-swap "${memory_gib}g" --cpus "$cpus" --user 0:0 --entrypoint /bin/bash \
    --mount "type=bind,src=$root,dst=/src,readonly" \
    --mount "type=bind,src=$out,dst=/run-output" \
    --mount "type=bind,src=$suite,dst=$suite,readonly" \
    --mount "type=bind,src=$board_xdc,dst=/pcie-board.xdc,readonly" \
    --env "VIVADO_ROOT=$vivado" --env "SCU200_PCIE_GEN=$pcie_gen" --env "SCU200_IMX477_RESUME=${resume:+1}" "${FPGA_IMAGE:-scu200-fpga:2026.2}" \
    -euc '
        # Vivado 2026.2 otherwise preloads an allocator incompatible with the
        # generated PCIe example on this container base.
        rm -f /.dockerenv
        exec setpriv --reuid "$1" --regid "$2" --clear-groups /usr/local/bin/fpga-entrypoint bash -euc "$3" bash "${@:4}"
    ' bash "$(id -u)" "$(id -g)" '
        if [[ -n $SCU200_IMX477_RESUME ]]; then
            cd /run-output/codec
            exec vivado -mode batch -nojournal -notrace -source /src/vivado/resume_imx477.tcl -tclargs "$4"
        fi
        mkdir -p /run-output/{preset,pcie,codec}
        cd /run-output/preset
        vivado -mode batch -nojournal -notrace -source /src/vivado/preset.tcl
        cd /run-output/pcie
        vivado -mode batch -nojournal -notrace -source /src/vivado/pcie/generate.tcl -tclargs "$PWD"
        vivado -mode batch -nojournal -notrace -source /src/vivado/pcie/implement.tcl -tclargs "$PWD" /pcie-board.xdc
        cd /run-output/codec
        vivado -mode batch -nojournal -notrace -source /src/vivado/full_shell.tcl -tclargs "$1" "$4" "$2" "$3"
    ' "$profile" "$stage" "$variant" "$jobs" 2>&1 | tee "$out/${resume:+resume-}build.log"
