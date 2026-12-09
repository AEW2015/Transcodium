#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
out="${SCU200_TEST_OUT:-$root/work/test}"
mkdir -p "$out"
cd "$out"

cc -std=c11 -O3 -fPIC -shared -Wall -Wextra -Werror \
    "$root/host/prores_pack.c" -o prores_pack.so
PYTHONDONTWRITEBYTECODE=1 python3 "$root/tests/prores_pack_test.py" prores_pack.so
PYTHONDONTWRITEBYTECODE=1 python3 "$root/tests/capture_writer_test.py"

python3 "$root/tests/av1_cdf_vectors.py"
iverilog -g2012 -s av1_cdf_tile_tb -o av1-cdf.vvp \
    "$root"/rtl/common/{av1_adaptive_tile,av1_cdf_bank,av1_cdf_update,entropy_step,tile_bytes}.sv \
    "$root/tests/av1_cdf_tile_tb.sv"
timeout 20s vvp av1-cdf.vvp | tee av1-cdf.log
grep -q '^AV1_CDF_TILE_PASS ' av1-cdf.log

python3 "$root/tests/av1_frame_packet_vectors.py"
iverilog -g2012 -s av1_frame_packet_tb -o av1-packet.vvp \
    "$root/rtl/common/av1_frame_packet.sv" "$root/tests/av1_frame_packet_tb.sv"
timeout 20s vvp av1-packet.vvp | tee av1-packet.log
grep -q '^AV1_FRAME_PACKET_PASS ' av1-packet.log

python3 "$root/tests/av1_frame_packet_vectors.py" --adaptive-tile
iverilog -g2012 -s av1_two_tile_backend_tb -o av1-backend.vvp \
    "$root"/rtl/common/{av1_two_tile_backend,av1_frame_packet,av1_adaptive_tile,av1_cdf_bank,av1_cdf_update,entropy_step,tile_bytes}.sv \
    "$root/tests/av1_two_tile_backend_tb.sv"
timeout 20s vvp av1-backend.vvp | tee av1-backend.log
grep -q '^AV1_TWO_TILE_BACKEND_PASS ' av1-backend.log

for config in '1 1 0' '4 1 0' '4 4 0' '4 4 4000' '4 4 4032' '4 4 4064' \
              '4 8 0' '4 16 0' '4 16 3808' '4 16 4064' \
              '8 16 0' '16 16 0' '16 16 3808' '16 16 4064'; do
    read -r writes reads offset <<< "$config"
    iverilog -g2012 -s packet_ddr_buffer_tb -o packet.vvp \
        -P "packet_ddr_buffer_tb.WRITE_BURST_BEATS=$writes" \
        -P "packet_ddr_buffer_tb.READ_BURST_BEATS=$reads" \
        -P "packet_ddr_buffer_tb.PAGE_OFFSET=$offset" \
        "$root/rtl/common/packet_ddr_buffer.sv" "$root/tests/packet_ddr_buffer_tb.sv"
    timeout 20s vvp packet.vvp | tee "packet-$writes-$reads-$offset.log"
    grep -q "^PACKET_REREAD_UNIT_PASS write=$writes read=$reads offset=$offset " "packet-$writes-$reads-$offset.log"
done

for credits in 4 8; do
    verilator --binary --timing --assert -j 2 -Wno-fatal --top-module packet_dma_read_window_tb \
        -GREQUESTS="$credits" --Mdir "obj-window-$credits" \
        "$root"/rtl/common/{packet_dma_read_rc,packet_dma_read_window}.sv \
        "$root/tests/packet_dma_read_window_tb.sv" > "window-$credits-build.log" 2>&1
    timeout 20s "./obj-window-$credits/Vpacket_dma_read_window_tb" | tee "window-$credits.log"
    grep -q "^PACKET_READ_WINDOW_PASS credits=$credits$" "window-$credits.log"
done

verilator --binary --timing --assert -j 2 -Wno-fatal --top-module prores_word_peek_tb \
    --Mdir obj-vlc "$root/rtl/prores/prores_word_peek.sv" "$root/tests/prores_word_peek_tb.sv" \
    > vlc-build.log 2>&1
timeout 30s ./obj-vlc/Vprores_word_peek_tb | tee vlc.log
grep -q '^VLC_SMALL_CODE_PASS ' vlc.log

for depth in 2 3; do
    verilator --binary --timing --assert -j 2 -Wno-fatal --top-module codec_descriptor_queue_tb \
        -GDEPTH="$depth" --Mdir "obj-queue-$depth" \
        "$root/rtl/common/codec_descriptor_queue.sv" "$root/tests/codec_descriptor_queue_tb.sv" \
        > "queue-$depth-build.log" 2>&1
    timeout 20s "./obj-queue-$depth/Vcodec_descriptor_queue_tb" | tee "queue-$depth.log"
done
grep -q '^CODEC_QUEUE_PASS ' queue-2.log
grep -q '^CODEC_QUEUE_3_PASS ' queue-3.log

for profile in hevc prores; do
    if [[ $profile == hevc ]]; then
        top=hevc_natural_scale_encode_axi
    else
        top=prores_transcode_axi
    fi
    verilator --lint-only --top-module "$top" -Wno-fatal \
        "$root"/rtl/common/*.sv "$root"/rtl/"$profile"/*.sv > "$profile-elaboration.log" 2>&1
    printf 'SCU200_CODEC_ELABORATION_PASS profile=%s\n' "$profile"
done

python3 "$root/tests/cabac_vectors.py"
verilator --binary --timing --assert -j 2 -Wno-fatal --top-module cabac_tb \
    --Mdir obj_cabac "$root"/rtl/hevc/{cabac,context_init}.sv "$root/tests/cabac_tb.sv" > cabac-build.log 2>&1
timeout 30s ./obj_cabac/Vcabac_tb | tee cabac.log
grep -q '^HEVC_CABAC_PASS ' cabac.log

python3 "$root/tests/make_prores.py"
verilator --cc --exe --build -j 2 -Wno-fatal --top-module prores_packet_decode_split \
    --Mdir obj_prores -GLANES=2 -GINTERLEAVED_IDCT=1 -GREAD_CLEAR=1 -GSTREAM_CAPTURE=1 \
    "$root"/rtl/prores/*.sv "$root/tests/prores_picture.cpp" > prores-build.log 2>&1
./obj_prores/Vprores_packet_decode_split prores 144 64 negative | tee prores.log
grep -q '^PRORES_FULL_PICTURE_PASS ' prores.log

verilator --binary --timing --assert -j 2 -Wno-fatal --top-module prores_dc_error_tb \
    --Mdir obj_prores_dc_error "$root"/rtl/prores/{prores_slice_entropy,prores_bit_reservoir,prores_word_peek}.sv \
    "$root/tests/prores_dc_error_tb.sv" > prores-dc-build.log 2>&1
timeout 20s ./obj_prores_dc_error/Vprores_dc_error_tb | tee prores-dc.log
grep -q '^PRORES_DC_ERROR_PASS ' prores-dc.log

python3 "$root/tests/make_raster.py"
verilator --cc --exe --build -j 2 -Wno-fatal --top-module scale_encode_hd \
    "$root"/rtl/common/{scale_encode_hd,nv12_down2,color_hd_spatial,tile_size_counter,entropy_step,tile_bytes}.sv \
    "$root/tests/scale_encode_hd.cpp" > scaler-build.log 2>&1
./obj_dir/Vscale_encode_hd input.nv12 scaled.nv12 3 --packed-luma | tee scaler.log
python3 "$root/tests/check_hd.py" scaled.nv12 rtl.obu 3 --spatial --spatial-exact --report quality.json
