#!/usr/bin/env bash
# SCU200 J31 VIO. Run between captures, on the currently programmed bench.
set -euo pipefail
camera=$(realpath "$(dirname "$0")/../../..")
bench=$(realpath -e "${1:?supply the live board directory}")
mode=${2:-status}
case "$mode" in status|bars|scene) ;; *) echo "Expected status, bars or scene" >&2; exit 2 ;; esac
[[ $# -le 2 && "$bench" == "$camera"/build/ports/board.* ]]
[[ $(cat /sys/module/scu200_transcode/refcnt) == 0 ]] || { echo "Codec busy" >&2; exit 1; }
grep -q J31_STREAM_ENABLED "$bench/sensor.log"
ltx=$(python3 -B - "$bench/resources.json" <<'PY'
import hashlib, json, pathlib, sys
meta = json.loads(pathlib.Path(sys.argv[1]).read_text())
path = pathlib.Path(meta["image"]) / "codec_shell.ltx"
if meta["mode"] != "paired-fast" or hashlib.sha256(path.read_bytes()).hexdigest() != meta["sha256"][path.name]:
    raise SystemExit("Expected matching SCU200 paired camera probes")
print(path)
PY
)
log="$bench/$mode-sensor.log"
vivado -mode batch -notrace -nojournal -log "$log" \
    -source "$camera/host/start_sensor_jtag.tcl" -tclargs "$mode" "$ltx"
case "$mode" in
    status) grep -q '^J31_SEEN_REQUEST_ERROR=' "$log" ;;
    bars) grep -qx J31_PATTERN=2 "$log" ;;
    scene) grep -qx J31_PATTERN=0 "$log" ;;
esac
