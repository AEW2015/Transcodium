#!/bin/bash
# Temporary volatile LFCPNX-100 session with automatic r7s8 restoration.
set -euo pipefail
cd "$(dirname "$0")/../.."
arch=${1:?F}
[[ $arch == F ]]
candidate=$(realpath -e "${2:?route}")
mapping=$(realpath -e "${3:?map}")
sha=${4:?reviewed SHA-256}
shift 4
[[ $sha =~ ^[0-9a-f]{64}$ && $candidate == "$PWD/$arch/"* && $mapping == "$PWD/$arch/"* ]]
R="$HOME/lattice-routes/certus-lpc7.4sDfkq7n"
base="$HOME/lattice-routes/link-check.yGp0sONL"
ref=$HOME/Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/build/av1-prototypes/quad/r7s8
py=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
node=/dev/lpc7-0000:07:00.0
dev=/sys/bus/pci/devices/0000:07:00.0
cache=$HOME/.cache/lattice-camera
prefix=${1:?prefix}
[[ "$prefix" =~ ^[a-zA-Z0-9]+$ && $# -eq 1 ]]
out=$PWD/improve/logs/session-$prefix-$(date +%Y%m%d-%H%M%S)
mkdir "$out"
exec 8>>"$cache/quad-test.lock"
flock -n 8
[[ $(hostname) == geto && $(cat "$R/resident-proof") == "$ref" ]]
[[ $(sha256sum "$ref/routed.bit" | cut -d' ' -f1) == 0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9 ]]
[[ $(sha256sum "$candidate/routed.bit" | cut -d' ' -f1) == "$sha" ]]
python3 -B improve/bench/finecheck.py "$candidate" --map "$mapping" >"$out/audit.json"
if [[ ! -e $candidate/SHA256SUMS ]]; then (cd "$candidate"; sha256sum routed.bit >SHA256SUMS); fi
for route in "$ref" "$candidate"; do
    (cd "$route"; sha256sum --check SHA256SUMS; [[ $(cat SHA256SUMS) == "$(sha256sum routed.bit)" ]])
    grep -Fxq 'PAR_SUMMARY::Number of unrouted conns = 0' "$route/par.log"
    [[ $(grep -c 'Timing Errors: 0 endpoints' "$route/routed.twr") == 3 ]]
    grep -Fq 'drc returned with no errors or warnings' "$route/drc.log"
done
sha256sum --check "$R/driver.sha256"
[[ $(sha256sum "$HOME/lattice-routes/camera30.xSZxQFS7/cp/seed2/routed.bit" | cut -d' ' -f1) == 073dabffe97da6b03a5a110fc302f56d5b40a95a178412fd57a50d3331f7874d ]]
for image in gamebub-h264-tools:1 cpnx-rtl-cosim:26.04 lattice-radiant-dev:latest; do docker image inspect "$image" >/dev/null; done
origmod=47704A471F952A5A2167B2B
testmod=CCD145D6D9E72C7E28D5C68
[[ $(uname -r) == 7.0.0-48-generic ]]
(cd again/astra/driver && sha256sum --check SHA256SUMS)
[[ $(sha256sum improve/bench/flight.py | cut -d" " -f1) == b4ea2bf9fc3e73ee9fa586dc1d84cf9414f61af83f12a4a5441ae55452551e93 ]]
check_device() {
    local expected=$origmod
    if [[ $1 == "$candidate" ]]; then expected=$testmod; fi
    [[ $(realpath /sys/class/tty/ttyUSB2) == */1-1:1.1/* && -c "$node" ]]
    [[ $(realpath "$dev/driver") == */lpc7 && $(cat /sys/module/lpc7/srcversion) == "$expected" ]]
    [[ $(cat "$dev/current_link_width") == 4 && $(cat "$dev/current_link_speed") == 8.0* ]]
    [[ $(cat "$dev/vendor") == 0x1204 && $(cat "$dev/device") == 0x9c25 ]]
    [[ $(head -1 "$dev/resource" | awk '{print $1}') == 0x00000000c4000000 ]]
    [[ $(cat /sys/module/lpc7/refcnt) == 0 ]]
    if fuser -s "$node" /dev/ttyUSB2 /dev/bus/usb/001/008; then return 3; fi
}
release_device() {
    local previous=$1 phase=$2
    exec 9>>"$cache/camera.lock"
    flock -n 9
    [[ $(cat "$R/resident-proof") == "$previous" ]]
    local identity=$previous
    if [[ $phase == return && $previous == "$ref" && $started == 1 && $(cat /sys/module/lpc7/srcversion) == "$testmod" ]]; then
        # An interrupt after insmod but before the permissions/receipt
        # step leaves the trial driver active under the previous proof.
        identity=$candidate
    fi
    check_device "$identity"
    (cd "$base"; python3 -B -c "import identify;identify.scan('1-1')") | tee "$out/$phase.log"
    grep -Fq 'JTAG_MATCH 1-1 CertusPro-NX LFCPNX-100' "$out/$phase.log"
    grep -Fq 'DONE=True BUSY=False FAIL=False' "$out/$phase.log"
    if [[ $phase == initial ]]; then
        "$py" -B -c 'import os,fcntl; f=os.open("/dev/lpc7-0000:07:00.0",os.O_RDWR|os.O_NOFOLLOW); fcntl.ioctl(f,0x4c08); os.close(f)'
    fi
    [[ $(cat /sys/module/lpc7/refcnt) == 0 ]]
    docker run --rm --pull never --network none --read-only --cap-drop ALL --cap-add SYS_MODULE \
       --security-opt no-new-privileges --user 0 --cpus 1 --memory 128m --memory-swap 128m \
       --entrypoint /usr/sbin/rmmod cpnx-rtl-cosim:26.04 lpc7
    flock -u 9
    exec 9>&-
}
load_image() {
    local img=$1 phase=$2 now
    now=$(date +%s)
    if [[ "$phase" == trial ]]; then
        [[ "$img" == "$candidate" ]]
        bash again/bench/load.sh "$img"
    else
        [[ "$img" == "$ref" ]]
        bash "$R/load-lpc7.sh" "$img"
    fi
    [[ $(cat "$R/resident-proof") == "$img" ]]
    check_device "$img"
    "$py" -B - "$img" "$out/$phase-receipt.json" "$now" "$base" <<'PY'
from pathlib import Path
from datetime import datetime
import sys, hashlib, json, shutil
img=Path(sys.argv[1])/'routed.bit'
digest=hashlib.sha256(img.read_bytes()).hexdigest()
for p in sorted(Path(sys.argv[4]).glob('lpc7_*/receipt.json'),key=lambda p:-p.stat().st_mtime):
    r=json.loads(p.read_text())
    if r['image']==str(img) and r['sha256']==digest and datetime.fromisoformat(r['start']).timestamp()>=int(sys.argv[3]) and r['exit']==0 and r['load_verified'] and not r['flash_programmed'] and r['part']=='LFCPNX-100':
        shutil.copy2(p,sys.argv[2]); break
else:raise RuntimeError('Missing SRAM load receipt')
PY
}
# Require the reviewed map, command layout and matching transport before release.
"$py" -B - "$prefix" "$arch" "$mapping" "$candidate" "$testmod" <<'ABI'
import sys
sys.path.insert(0,'improve/bench')
from shared import *
from board_run import lpc7
prefix,a,mapping,route,src=sys.argv[1:]
c=config(prefix)
checked(c)
assert c['a']==a and c['short'] is True and c['input_bytes']==1150976 and c['srcversion']==src
assert Path(mapping)==ROOT/c['mapping'] and Path(route)==ROOT/c['route']
assert (lpc7.FRAME.size,lpc7.FRAME_BYTES,lpc7.ENVELOPE_BYTES)==(48,3133440,524288)
assert (lpc7.LPC7_FRAME,lpc7.LPC7_RESET)==(0xc0304c07,0x4c08)
ABI
"$py" -B improve/bench/flight.py "$candidate" "$sha" "$arch" "$out" "$prefix" --preflight > "$out/inputs.log"
started=0
restore_board() {
    local rc=$?
    trap - EXIT
    trap '' INT TERM
    exec 9>&-
    if [[ $(cat "$R/resident-proof") == "$candidate" ]]; then
        release_device "$candidate" return
    elif [[ -e /sys/module/lpc7 ]]; then
        [[ $(cat "$R/resident-proof") == "$ref" ]]
        if (( ! started )); then exit "$rc"; fi
        echo "Load interrupted before receipt. Checking the idle endpoint before restoration."
        release_device "$ref" return
    fi
    [[ ! -e /sys/module/lpc7 && ! -e "$node" && ! -e "$dev/driver" ]]
    load_image "$ref" rollback
    echo "Restored $ref"
    exit "$rc"
}
trap restore_board EXIT
trap 'exit 130' INT TERM
release_device "$ref" initial
started=1
load_image "$candidate" trial
"$py" -B improve/bench/flight.py "$candidate" "$sha" "$arch" "$out" "$prefix" | tee "$out/capture.log"
