#!/usr/bin/env bash
set -euo pipefail
codec=${1:?Specify h264, hevc or av1}
out=${2:?Specify a new run directory under native-smoke}
seconds=${3:-300}
capture_cpu=${4:-6}
[[ $seconds =~ ^[1-9][0-9]{0,2}$ ]]
(( seconds <= 300 ))
lab=$(realpath -e -- "${SCU200_LAB:-$HOME/amd-docker/scu200}")
helpers=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source_tree=$(cd -- "$helpers/../.." && pwd)
work=$lab/work/transcode-demo
smoke=$work/native-smoke
out=$(realpath -e -- "$out")
[[ $out == "$smoke"/soak.* && -d $out && ! -e $out/stop ]]
phase=soak-$codec
case "$codec" in
    h264)
        reports=$(<"$smoke/pcm-prefetch-live.C0ipKB/h264/report-directory")
        image_sha=fb02787868341f119cdc50f62a6578dc4df084096a92b4f433c858484e3dfa68
        gold=$smoke/prores-h264-pcm-blackmagic-clean.QSkbAY/capture-full
        gold_sha=c6d73b904208f176dc4aa7ba163113b16b638fca1101dcb7c476035a31436727
        ;;
    hevc)
        reports=$(<"$smoke/pcm-prefetch-live.C0ipKB/hevc/report-directory")
        image_sha=a391817794b08cb51666aab0e06f3046236977410787a4fc87c0b0c9151bb8cb
        gold=$smoke/prores-hevc-blackmagic-135.vsgszp/capture-full
        gold_sha=4cc592d80c0c81d11a02b4e6350ba7eb2ccebaafc362f8ab8ed32a3ee2643221
        ;;
    av1)
        reports=$(<"$smoke/prores-av1-gplus-queue8-32.Nf0QGY/candidate-report-dir")
        image_sha=4ee86a3d8462ee4097c85ab3e20d1f40062dd3c5a7606eb6823d76f322adec8f
        gold=$smoke/prores-av1-blackmagic-full.kJyF3b/oracle/fixture
        gold_sha=edb845db831aff6b54744bf46331dcf2be4b6bac7d9713adccabbc1e94f4dc64
        ;;
    *) exit 2 ;;
esac
if [[ $codec == av1 ]]; then
    bind_operation=bind-prores
    module_sha=2882c673265884cb42746f06d191cf7d8cab16f66523c13cab1b9aa0a2031348
else
    bind_operation=bind-full-picture
    module_sha=40bf3b1b3b766f9cc25332d268f76223d68bbd20e5309df2251c5bc23eb3a23c
fi
rollback=$work/platform/full-shell-natural-color-overnight-read32-group-incremental/codec_shell.pdi
rollback_source=$work/fixtures/native-uhd-two-picture
pci=/sys/bus/pci/devices/0000:01:00.0
node=/dev/scu200-codec-0000:01:00.0
[[ $capture_cpu =~ ^[0-9]+$ ]]
server=
restore_required=0
export PYTHONDONTWRITEBYTECODE=1

bench() { /usr/bin/sudo -n /usr/local/sbin/scu200-bench "$@"; }
check_hash() { printf '%s  %s\n' "$1" "$2" | sha256sum --strict --check; }
bound_driver() { if [[ -L $pci/driver ]]; then basename -- "$(readlink -- "$pci/driver")"; fi; }
check_id() { [[ $(setpci -s 0000:01:00.0 VENDOR_ID DEVICE_ID | paste -sd ' ' -) == '10ee d004' ]]; }
check_link() {
    check_id && [[ $(<"$pci/current_link_speed") == '16.0 '* && $(<"$pci/current_link_width") == 4 ]];
}
require_idle() {
    local status=0
    bench in-use codec || status=$?
    [[ $status == 1 ]] || { echo "Codec idle check returned $status" >&2; return 1; }
}
release_driver() {
    local driver
    driver=$(bound_driver)
    if [[ -n $driver ]]; then
        [[ $driver == scu200_transcode ]] && require_idle && bench unbind "$driver" || return 1
    fi
    [[ ! -L $pci/driver ]]
}
vivado_hw() {
    local label=$1
    shift
    FPGA_OUTPUT="$lab" FPGA_HOST_NETWORK=1 FPGA_VIVADO_NO_CONTAINER_PRELOAD=1 \
        FPGA_CONTAINER_MEMORY_GIB=3 FPGA_CONTAINER_CPUS=1 "$lab/run.sh" scu200 \
        bash -ec 'cd "$1" && shift && exec timeout --kill-after=10s 120s vivado "$@"' \
        bash "/output/${out#"$lab/"}" -mode batch -nojournal -notrace \
        -log "$label-vivado.log" -source "$@" > "$out/$label.log" 2>&1
}
program() {
    vivado_hw "$1" /output/pcie-lite-dma/program.tcl -tclargs "/output/${2#"$lab/"}" &&
        grep -x 'SCU200 DONE=1' "$out/$1.log"
}
rebind() {
    local operation=$1 attempt
    for attempt in {1..30}; do
        if check_link; then break; fi
        sleep 0.2
    done
    check_link && bench prepare && bench restore-decode "$bar" &&
        [[ $(setpci -s 0000:01:00.0 BASE_ADDRESS_0) == "$bar" ]] &&
        bench probe-bar 0x53435003 && bench "$operation" && bench grant &&
        [[ $(bound_driver) == scu200_transcode && -r $node && -w $node ]]
}
restore() {
    release_driver || return 1
    if check_id; then bench prepare || return 1; fi
    program "$phase-restore" "$rollback" && rebind bind || return 1
    bench pci-status endpoint > "$out/$phase-restored-pci.log" || return 1
    [[ $(< /sys/module/scu200_transcode/srcversion) == C6B14BA06D901F98918835F ]]
}
verify_restored_capture() {
    local receipt
    receipt=$(mktemp -d "$out/restored-smoke.XXXXXX") || return 1
    timeout 20s taskset -c "$capture_cpu" python3 "$source_tree/host/capture.py" "$node" \
        "$rollback_source/input.hevc" "$rollback_source/manifest.json" "$receipt/capture" \
        --frames 2 --unpaced &&
        check_hash 7fe8f3694f248044e667c19ed6284fc98d15c24b9a0bf5cb7c3032e28cb7e5bf "$receipt/capture/capture.obu"
}
cleanup() {
    local status=$? rollback_status=0
    trap - EXIT
    trap '' INT TERM
    if [[ -n ${worker:-} ]]; then
        touch "$out/stop"
        wait "$worker" || true
    fi
    if (( restore_required )); then
        restore || rollback_status=$?
        printf 'SCU200_HEVC_RESTORE phase=%s status=%s\n' "$phase" "$rollback_status"
        if (( rollback_status == 0 )); then
            touch "$out/$phase-restore-complete"
            if verify_restored_capture; then
                touch "$out/$phase-restore-smoke-pass"
            else
                status=1
            fi
        else
            status=1
        fi
    fi
    if [[ -n $server ]]; then
        docker logs "$server" > "$out/$phase-hw-server.log" 2>&1 || true
        docker stop --timeout 3 "$server" >/dev/null 2>&1 || true
    fi
    exit "$status"
}

# JTAG and Vivado need room after the implementation container releases memory.
for attempt in {1..90}; do
    if awk '/^MemAvailable:/ {exit !($2>=8*1024*1024)}' /proc/meminfo; then break; fi
    sleep 5
done
awk '/^MemAvailable:/ {exit !($2>=8*1024*1024)}' /proc/meminfo

exec 9>"$work/bench.lock"
flock -n 9
exec 8>"$work/overnight-2026-12-04/vivado-heavy.lock"
flock -n 8
trap cleanup EXIT
trap 'touch "$out/stop"; exit 130' INT TERM
input_dir=$smoke/blackmagic-all-frames.yVMQNx
python3 "$source_tree/vivado/check_routed_reports.py" "$reports"
image=$reports/codec_shell.pdi
check_hash "$image_sha" "$image"
check_hash a5ff73a5a68a54b5fce4cd2ac07fa86a6f9406b42cca598032d5ab44f541db9d "$input_dir/input.icpf"
taskset -c "$capture_cpu" true
docker image inspect scu200-fpga:2026.2 >/dev/null
python3 "$helpers/live_capture.py" "$codec" "$out" "$input_dir" "$gold" "$gold_sha" "$seconds" "$capture_cpu" --check
bench ping
bench verify-module 008460c161955dcf35bf2b7a56c3704b18211737f659f93335d9618f6e33a6ec
bench verify-module "$module_sha"
require_idle
check_link
[[ $(bound_driver) == scu200_transcode && $(< /sys/module/scu200_transcode/srcversion) == C6B14BA06D901F98918835F ]]
[[ $(<"$pci/power/control") == on && $(< /sys/bus/pci/devices/0000:00:01.1/power/runtime_status) == active ]]
bar=$(setpci -s 0000:01:00.0 BASE_ADDRESS_0)
[[ $bar =~ ^[0-9a-f]{8}$ && $bar != 00000000 && $bar != ffffffff ]]
bench pci-status endpoint > "$out/$phase-initial-pci.log"
check_hash 9b0a18d60c7f21f065afa940ec407ccbcc7864d3dcb704746bc63cb3a76f3711 "$rollback"
cp -- "$image" "$out/candidate.pdi"
check_hash "$image_sha" "$out/candidate.pdi"
if [[ -z $(ss -H -ltn '( sport = :3122 )') ]]; then
    cables=()
    while read -r line; do
        if [[ $line =~ ^Bus\ ([0-9]{3})\ Device\ ([0-9]{3}): ]]; then
            device="/dev/bus/usb/${BASH_REMATCH[1]}/${BASH_REMATCH[2]}"
            if udevadm info -q property -n "$device" | grep -Fxq 'ID_SERIAL_SHORT=464263449021'; then cables+=("$device"); fi
        fi
    done < <(lsusb -d 0403:6011)
    [[ ${#cables[@]} == 1 && -w ${cables[0]} ]]
    suite=$(realpath -e "$lab/tools/2026.2")
    server="scu200-transcodium-jtag-$$"
    docker run -d --rm --init --name "$server" --device "${cables[0]}" \
        --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
        --memory 1g --memory-swap 1g --cpus 1 \
        -p 127.0.0.1:3122:3122 --mount "type=bind,src=$suite,dst=$suite,readonly" \
        -e "VIVADO_ROOT=$suite/Vivado" scu200-fpga:2026.2 hw_server -s tcp::3122 8>&- 9>&- >/dev/null
    for attempt in {1..20}; do
        if [[ -n $(ss -H -ltn '( sport = :3122 )') ]]; then break; fi
        sleep 0.25
    done
    [[ -n $(ss -H -ltn '( sport = :3122 )') ]]
fi
vivado_hw "$phase-jtag" /output/av1-encode-sim/board/check_jtag.tcl
grep '^SCU200_JTAG_PASS ' "$out/$phase-jtag.log"
check_link
require_idle
restore_required=1
echo SCU200_SOAK_PROGRAMMING "$codec"
release_driver
bench prepare
program "$phase-candidate" "$out/candidate.pdi"
rebind "$bind_operation"
bench pci-status endpoint > "$out/prores-pci.log"
awk '
    match($0, /MaxReadReq [0-9]+ bytes/) {
        value=substr($0,RSTART+11,RLENGTH-17)+0
        if (value>=128) valid=1
    }
    END {exit !valid}
' "$out/prores-pci.log"

echo SCU200_PACKED128_MRRS_PASS
PYTHONUNBUFFERED=1 timeout --kill-after=10s "$((seconds+55))s" \
    taskset -c "$capture_cpu" python3 "$helpers/live_capture.py" \
    "$codec" "$out" "$input_dir" "$gold" "$gold_sha" "$seconds" "$capture_cpu" &
worker=$!
status=0
wait "$worker" || status=$?
worker=
exit "$status"
