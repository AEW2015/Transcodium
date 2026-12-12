#!/usr/bin/env bash
set -euo pipefail

camera=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source_root=${SCU200_TRANSCODE_SOURCE:-$(realpath "$camera/../..")}
stage=${1:-route}
mkdir -p "$camera/build/camera-av1-source"
pcie_xdc="$camera/build/camera-av1-source/pcie-only.xdc"
head -n 5 "$camera/scu200-revb.xdc" > "$pcie_xdc"

export FPGA_HOST_NETWORK=${FPGA_HOST_NETWORK:-0}
export SCU200_PCIE_GEN=${SCU200_PCIE_GEN:-3}
export SCU200_AV1_QINDEX=${SCU200_AV1_QINDEX:-80}
export SCU200_AV1_CAMERA_MODE=${SCU200_AV1_CAMERA_MODE:-paired-overlap}
export SCU200_PCIE_BOARD_XDC="$pcie_xdc"
if [[ ${SCU200_AV1_CAMERA_MODE:-live} == replay ]]; then
    unset SCU200_IMX477_SOURCE
else
    export SCU200_IMX477_SOURCE="$camera"
fi
export SCU200_AV1_FIXED_ASSETS=${SCU200_AV1_FIXED_ASSETS:-"$source_root/work/av1-full-picture/xsim"}
export SCU200_AV1_FULL_CODEC_MHZ=187.5 SCU200_AV1_PARALLEL_TILES=1 SCU200_AV1_WINDOW_MEMORY=1
export SCU200_AV1_PACKED_ROWS=1 SCU200_AV1_DUAL_SOURCE=1 SCU200_AV1_OVERLAP_INTER_PLANES=1
export SCU200_AV1_TILE_ADDRESS_WIDTH=17 SCU200_AV1_ENTROPY_FAST_PATH=1 SCU200_AV1_ENTROPY_COMMIT_RETIRE=1
export SCU200_AV1_SIGN_RECORD_REUSE=1 SCU200_AV1_COEFF_BLOCK_SLOTS=8
exec bash "$source_root/vivado/run.sh" prores "$stage" prores-av1-full
