#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
packets=$(realpath -e -- "${1:?Supply the original ProRes packet directory}")
oracle=$(realpath -e -- "${2:?Supply the full-HD oracle directory}")
out=${3:?Supply a new result directory}
case "${4:-qp26}" in
    qp26) codec=h264; pcm_codec=0 ;;
    h264-pcm) codec=h264; pcm_codec=1 ;;
    hevc-pcm) codec=hevc; pcm_codec=2 ;;
    hevc-pcm-wide) codec=hevc; pcm_codec=3 ;;
    *) printf 'Expected qp26, h264-pcm, hevc-pcm, or hevc-pcm-wide\n' >&2; exit 2 ;;
esac
result_read_beats=${RESULT_READ_BURST_BEATS:-$((pcm_codec ? 16 : 1))}
case "$result_read_beats" in
    1|16) ;;
    *) printf 'RESULT_READ_BURST_BEATS must be 1 or 16\n' >&2; exit 2 ;;
esac
if [[ -n ${VIVADO_ROOT:-} ]]; then export PATH="$VIVADO_ROOT/bin:$PATH"; fi
tool_root=${VIVADO_ROOT:-$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")}
mkdir -- "$out"
cd "$out"

printf 'index,input_bytes,output_bytes,input_cycle,keyframe,reserved0,reserved1\n' >frames.csv
reference="reference.$codec"
pcm_sources=()
if (( pcm_codec )); then
    cp -- "$oracle/reference.annexb" "$reference"
    cp -- "$oracle/reference.i420" reference.i420
    pcm_bytes=$(wc -c <"$reference")
    (( pcm_bytes > 0 && pcm_bytes % 3 == 0 ))
    pcm_sources+=("$root/rtl/avc/avc_pcm.sv" "$root/rtl/avc/avc_pcm_full_encode.sv"
        "$root/rtl/hevc_encode/hevc_pcm_full_encode.sv")
    python3 "$root/vivado/generate_hevc_pcm_wrapper.py" prores_hevc_full_pcm_axi.sv
    pcm_sources+=(prores_hevc_full_pcm_axi.sv)
    if (( pcm_codec == 3 )); then
        python3 "$root/vivado/generate_hevc_pcm_wrapper.py" prores_hevc_full_pcm_wide_axi.sv --wide
        pcm_sources+=(prores_hevc_full_pcm_wide_axi.sv "$root/rtl/hevc_encode/hevc_pcm_full_encode_wide.sv")
    fi
fi
for index in 0 1 2; do
    packet="$packets/packet-$index.icpf"
    if (( pcm_codec )); then
        bytes=$((pcm_bytes / 3))
    else
        printf -v frame 'picture-%03d' "$index"
        access_unit="$oracle/$frame.h264"
        bytes=$(wc -c <"$access_unit")
        cat "$access_unit" >>"$reference"
        cat "$oracle/$frame-expected.i420" >>reference.i420
    fi
    printf '%s,%s,%s,0,1,0,0\n' "$index" "$(wc -c < "$packet")" "$bytes" >>frames.csv
    ln -s -- "$packet" "input-$index.bin"
done

timeout --kill-after=5s 120s xvlog --sv \
    "$tool_root"/data/ip/xpm/{xpm_cdc/hdl/xpm_cdc.sv,xpm_memory/hdl/xpm_memory.sv,xpm_fifo/hdl/xpm_fifo.sv} \
    "$root/rtl/avc/avc_cavlc_tables.sv" \
    "$root"/rtl/avc/{cavlc_residual4x4,avc_annexb_nal,avc_intra_qp26,avc_intra_slice_pack,avc_prepared_row_cache,avc_prepared_full_intra,avc_prepared_row_refill_axi}.sv \
    "${pcm_sources[@]}" \
    "$root"/rtl/{common,prores}/*.sv \
    "$root"/tests/{pcie_queued_prores_cdc_tb,queued_shared_ddr_model,codec_clock_bridge_tb}.sv >compile.log 2>&1
xvlog "$tool_root/data/verilog/src/glbl.v" >>compile.log 2>&1
timeout --kill-after=5s 120s xelab codec_clock_bridge_tb glbl -L unisims_ver -mt off \
    -generic_top RESULT_WIDTH="$((pcm_codec == 3 ? 17 : 8))" -s avc_fence_bridge >bridge-elaborate.log 2>&1
timeout --kill-after=5s 30s xsim avc_fence_bridge -runall -log bridge.log
grep -q '^CODEC_CLOCK_BRIDGE_PIPELINE_PASS ' bridge.log
timeout --kill-after=5s 120s xelab pcie_queued_prores_cdc_tb glbl -L unisims_ver -mt off \
    -generic_top AVC_FULL=1 -generic_top PCM_CODEC="$pcm_codec" -generic_top CODEC_CLOCK_KHZ=187500 \
    -generic_top INPUT_WRITE_BURST_BEATS=16 -generic_top INPUT_READ_BURST_BEATS=16 \
    -generic_top RESULT_READ_BURST_BEATS="$result_read_beats" \
    -generic_top READ_WINDOW=4 -s avc_full_pins >elaborate.log 2>&1
timeout --kill-after=10s 950s xsim avc_full_pins -runall -testplusarg ref=. -testplusarg host_rc_extra_cycles=176 \
    -testplusarg packet_reread_width=16 -log xsim.log
grep -Eq '^QUEUED_CDC_PASS frames=3 bytes=[1-9][0-9]* .* pcie_fences=3$' xsim.log
capture=native-pins.$codec
cmp "$reference" "$capture"
if [[ $codec == hevc ]] && ! command -v ffmpeg >/dev/null; then
    gst-launch-1.0 -q filesrc location="$capture" blocksize="$bytes" '!' \
        'video/x-h265,stream-format=byte-stream,alignment=au' '!' avdec_h265 '!' \
        'video/x-raw,format=I420,width=1920,height=1080' '!' filesink location=decoded.i420
    cmp reference.i420 decoded.i420
else
    ffmpeg -nostdin -v error -xerror -err_detect explode -threads 1 -c:v "$codec" -f "$codec" -i "$capture" \
        -map 0:v:0 -pix_fmt yuv420p -fps_mode passthrough -f rawvideo - | cmp reference.i420 -
fi
printf 'AVC_FULL_PICTURE_PCIE_PASS frames=3 samples=9331200\n'
