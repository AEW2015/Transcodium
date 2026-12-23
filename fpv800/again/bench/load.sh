#!/usr/bin/env bash
set -euo pipefail
proof=$(realpath -e "${1:?certus timing proof directory required}")
pages="$HOME/lattice-routes/certus-lpc7.4sDfkq7n"
bench=$HOME/Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench
loader=$HOME/lattice-routes/certus-fast-live.97ZAO1vE/load.sh
driver=$(realpath -e "$(dirname "$0")"/../astra/driver/lpc7.ko)
[[ "$proof" == "$HOME/Transcodium-CertusPro-AV1/fpv800/"[FH]/build/* ]]
[[ $(sha256sum "$driver" | cut -d' ' -f1) == e7e5e578b302bcbcefa11eb5613a17e4de059ff0825264f7f325b71b03756ef3 && $(uname -r) == 7.0.0-48-generic ]]
sha256sum --check "$pages/driver.sha256"
node=/dev/lpc7-0000:07:00.0
device=/sys/bus/pci/devices/0000:07:00.0
(cd "$proof" && sha256sum --check SHA256SUMS)
grep -Fxq 'PAR_SUMMARY::Number of unrouted conns = 0' "$proof/par.log"
[[ $(grep -c 'Timing Errors: 0 endpoints' "$proof/routed.twr") -eq 3 ]]
grep -Fq 'drc returned with no errors or warnings' "$proof/drc.log"
for name in lpc3 lpc4 lpc5 lpc7; do
    [[ ! -e /sys/module/$name ]]
done
export PAGES=$pages PYTHONPATH="$bench/live"
digest=$(cut -d' ' -f1 "$proof/SHA256SUMS")
tag="lpc7_$(date +%Y%m%d_%H%M%S)_$$"
bash "$loader" "$tag" "$proof/routed.bit" "$digest"
exec 9>"$HOME/.cache/lattice-camera/camera.lock"
flock -n 9
docker run --rm --pull never --network none --read-only --cap-drop ALL --cap-add SYS_MODULE \
    --security-opt no-new-privileges --user 0 --cpus 1 --memory 128m --memory-swap 128m \
    -v "$driver:/lpc7.ko:ro" --entrypoint /usr/sbin/insmod cpnx-rtl-cosim:26.04 /lpc7.ko
for i in {1..20}; do [[ ! -c $node ]] || break; sleep .1; done
[[ $(realpath "$device/driver") == */lpc7 && -c $node ]]
docker run --rm --pull never --network none --read-only --cap-drop ALL --cap-add FOWNER \
    --user 0 --memory 128m --memory-swap 128m --mount "type=bind,source=$node,target=/device" \
    -v "$pages/grant-node.py:/grant-node.py:ro" --entrypoint /usr/bin/python3 \
    cpnx-rtl-cosim:26.04 /grant-node.py "$(id -u)" 10
test -r "$node" && test -w "$node"
printf '%s\n' "$proof" > "$pages/resident-proof"
