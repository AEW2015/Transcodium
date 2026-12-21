#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Usage: %s CAMPAIGN_DIRECTORY\n' "${0##*/}" >&2
    exit 2
fi

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
hawkeye=$(cd -- "$here/../../../.." && pwd)
workspace=$(realpath "${HAWKEYE_QUARTUS_WORKSPACE:-$HOME/quartus26-mcp-demos}")
guard=${HAWKEYE_QUARTUS_GUARD:-$HOME/.local/bin/hawkeye-quartus-guard}
campaign=$(realpath "$1")
case "$campaign/" in
    "$workspace/"*) ;;
    *) printf 'The campaign must be in the Quartus workspace.\n' >&2; exit 2 ;;
esac

fit="$campaign/paired/fit-project"
profile="$campaign/paired/profile.json"
base=$(jq -er '.base_id' "$profile")
candidate=$(jq -er '.source_identity.av1_sequence_header.camera_six_capture_sha256' "$profile")
fit_hash=$(sha256sum "$fit/preparation.json" | cut -d' ' -f1)
model_hash=$(sha256sum "$campaign/paired/model-project/preparation.json" | cut -d' ' -f1)
jq -e --arg fit "$fit_hash" --arg model "$model_hash" '
    .source_identity.local_control_receipts_sha256 and
    .preparation_sha256 == {"fit-project": $fit, "model-project": $model}
' "$profile" >/dev/null
jq -e --arg base "$base" --arg prep "$model_hash" --arg capture "$candidate" '
    .base_id == $base and .candidate_preparation_sha256 == $prep and .capture_sha256 == $capture and
    .physical_hardware == false and .frames == 6 and .distinct_source_pictures == 6 and
    .fps_first_to_last > 30 and .misses_50ms == 0
' "$campaign/six/result.json" >/dev/null

audits=(audit_p1_coeff_timing audit_p1_idct_timing audit_p1_fdct_timing audit_q116_packet_start)
mode=local-controls
if [[ $(jq -r '.source_identity | has("f49_timing_receipts_sha256")' "$profile") == true ]]; then
    mode=f49-successor
    PYTHONPATH="$here" python3 -B - "$profile" "$campaign/mixer-four/result.json" <<'PY'
import json
from pathlib import Path
import sys

from compose_q116_f49_timing import oracle_matches
from stage_q116_chroma_fdct_capture import CORE, WRAPPER

profile, mixer = (json.loads(Path(name).read_bytes()) for name in sys.argv[1:])
identity = profile["source_identity"]
overrides = mixer["source_overrides_sha256"]
if (not oracle_matches(identity) or mixer["candidate_base_id"] != profile["base_id"] or
        mixer["physical_hardware"] is not False or mixer["frames"] != 4 or
        mixer["cycles_inside_32_hz"] != 3_906_250 - mixer["maximum_release_cycles"] or
        mixer["cycles_inside_32_hz"] < 0 or
        set(mixer["stock_i420_sha256"]) != {"libdav1d", "libaom-av1"} or
        len(set(mixer["stock_i420_sha256"].values())) != 1 or
        any(overrides.get(str(name)) != identity["rtl_changes_sha256"][str(name)] for name in (CORE, WRAPPER))):
    raise SystemExit("The f49 successor needs its exact four-picture mixer receipt within the 32 Hz budget.")
PY
    audits+=(audit_q116_chroma_capture audit_q116_bank_rx_boundaries)
fi

signoff="$campaign/signoff"
if [[ -e "$signoff/compile.log" ]]; then
    printf 'This candidate already has a compile transcript.\n' >&2
    exit 2
fi
for source in tests/prores-lt-functional/audit_timing.py tests/p1-native-replay/audit_p1_bar_write_id.tcl \
    quartus/prores-av1-1080p-native-readback-verify-v4/timing/audit_p1_v4_hip.tcl \
    quartus/hevc-av1-1080p-native-lease-address-v6-no-alias-regions/timing/verify_postfit.py; do
    install -D -m 0644 "$hawkeye/$source" "$signoff/$source"
done
for audit in "${audits[@]}"; do
    install -D -m 0644 "$here/$audit.tcl" "$signoff/$audit.tcl"
done
install -D -m 0644 "$hawkeye/tests/prores-lt-functional/p4-address/audit_p4_phy_reset_placement.tcl" \
    "$signoff/audit_p4_phy_reset_placement.tcl"

cat > "$signoff/run-in-container.sh" <<'SH'
set -euo pipefail
signoff=$1
base=$2
mode=$3
quartus=/opt/altera/quartus/bin
project=hawkeye_prores_av1_fit
audit_timing="$signoff/tests/prores-lt-functional/audit_timing.py"
trap 'printf "%s\n" "$?" > "$signoff/terminal-status"' EXIT
python3 - "$audit_timing" "$base" <<'PY'
from pathlib import Path
from runpy import run_path
import sys

if run_path(sys.argv[1])["verify_sources"](Path.cwd(), "p1") != sys.argv[2]:
    raise SystemExit("The P1 fit sources do not match the replayed candidate.")
PY
"$quartus/quartus_sh" --flow compile "$project" > "$signoff/compile.log" 2>&1
status=0
python3 "$audit_timing" p1 . "$signoff/compile.log" "$signoff/p1" \
    --quartus-sta "$quartus/quartus_sta" --readback-byte-pipeline > "$signoff/audit.log" 2>&1 || status=1
audits=(audit_p1_coeff_timing audit_p1_idct_timing audit_p1_fdct_timing \
        audit_q116_packet_start audit_p4_phy_reset_placement)
if [[ $mode == f49-successor ]]; then
    audits+=(audit_q116_chroma_capture audit_q116_bank_rx_boundaries)
fi
for audit in "${audits[@]}"; do
    extra=()
    if [[ $audit == audit_p4_phy_reset_placement ]]; then
        extra+=(local-native)
    fi
    "$quartus/quartus_sta" -t "$signoff/$audit.tcl" "$project" "$signoff/$audit" "${extra[@]}" \
        > "$signoff/$audit.log" 2>&1 || status=1
done
python3 - "$signoff/p1/bound-audit.json" <<'PY' || status=1
import json
from pathlib import Path
import sys

receipt = json.loads(Path(sys.argv[1]).read_text())
if not (receipt["routed_timing_pass"] and receipt["named_timing_pass"]):
    raise SystemExit("The P1 image failed routed or named timing.")
PY
exit "$status"
SH

container_signoff=/workspace"${signoff#"$workspace"}"
"$guard" "$fit" /bin/bash "$container_signoff/run-in-container.sh" "$container_signoff" "$base" "$mode"
