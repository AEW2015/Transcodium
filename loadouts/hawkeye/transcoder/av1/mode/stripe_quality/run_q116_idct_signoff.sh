#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Usage: %s CAMPAIGN_DIRECTORY\n' "${0##*/}" >&2
    exit 2
fi

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
loadout=$(realpath "$here/../../../..")
workspace=$(realpath "${HAWKEYE_QUARTUS_WORKSPACE:-$HOME/quartus26-mcp-demos}")
guard=${HAWKEYE_QUARTUS_GUARD:-$HOME/.local/bin/hawkeye-quartus-guard}
campaign=$(realpath "$1")
fit="$campaign/paired/fit-project"
model="$campaign/paired/model-project"
base=$(jq -er '.base_id' "$campaign/paired/profile.json")
case "$campaign/" in
    "$workspace/"*) ;;
    *) printf 'The campaign must be in the Quartus workspace.\n' >&2; exit 2 ;;
esac

fit_hash=$(sha256sum "$fit/preparation.json" | cut -d' ' -f1)
model_hash=$(sha256sum "$model/preparation.json" | cut -d' ' -f1)
jq -e --arg fit "$fit_hash" --arg model "$model_hash" '
    .preparation_sha256 == {"fit-project": $fit, "model-project": $model} and
    .source_identity.inverse_transform == "interleaved-four-vector-inverse-dct" and
    (.source_identity.hip_fit_evidence.capture_targets | length > 0)
' "$campaign/paired/profile.json" >/dev/null
jq -e --arg base "$base" --arg prep "$model_hash" '
    .base_id == $base and .candidate_preparation_sha256 == $prep and
    .physical_hardware == false and .frames == 6 and
    .fps_first_to_last > 30 and .misses_50ms == 0
' "$campaign/six/result.json" >/dev/null
jq -e --arg base "$base" '
    .candidate_base_id == $base and .physical_hardware == false and
    .frames == 4 and .cycles_inside_32_hz >= 0
' "$campaign/mixer-four/result.json" >/dev/null
if jq -e '.source_identity.forward_transform' "$campaign/paired/profile.json" >/dev/null; then
    jq -e --slurpfile mixer "$campaign/mixer-four/result.json" '
        .source_identity as $identity |
        ($mixer[0].source_overrides_sha256 // {}) as $checked |
        ($checked | length > 0) and
        (all($checked | to_entries[]; .value == $identity.rtl_changes_sha256[.key])) and
        (["av1_dct_line.sv", "av1_dct_square_core.sv"] +
            (if $identity.fdct_multiplier_width then ["av1_fdct_square.sv"] else [] end) |
            all(.[]; $checked["codec-rtl/p1-stripe/" + .] != null))
    ' "$campaign/paired/profile.json" >/dev/null
fi
if jq -e '.source_identity.av1_sequence_header' "$campaign/paired/profile.json" >/dev/null; then
    jq -e --slurpfile six "$campaign/six/result.json" --slurpfile mixer "$campaign/mixer-four/result.json" '
        .source_identity as $identity |
        "codec-rtl/p1-stripe/av1_camera_packet_prefix.sv" as $prefix |
        $identity.av1_sequence_header.camera_six_capture_sha256 == $six[0].capture_sha256 and
        $identity.rtl_changes_sha256[$prefix] != null and
        $identity.rtl_changes_sha256[$prefix] == $mixer[0].source_overrides_sha256[$prefix]
    ' "$campaign/paired/profile.json" >/dev/null
fi

signoff="$campaign/signoff"
if [[ -e "$signoff/compile.log" ]]; then
    printf 'This candidate already has a compile transcript.\n' >&2
    exit 2
fi
install -d "$signoff"
for source in \
    tests/prores-lt-functional/audit_timing.py \
    tests/p1-native-replay/audit_p1_bar_write_id.tcl \
    quartus/prores-av1-1080p-native-readback-verify-v4/timing/audit_p1_v4_hip.tcl \
    quartus/hevc-av1-1080p-native-lease-address-v6-no-alias-regions/timing/verify_postfit.py; do
    install -D -m 0644 "$loadout/$source" "$signoff/$source"
done
install -m 0644 "$here/audit_p1_coeff_timing.tcl" "$here/audit_p1_idct_timing.tcl" "$signoff/"
forward=0
if jq -e '.source_identity.forward_transform' "$campaign/paired/profile.json" >/dev/null; then
    install -m 0644 "$here/audit_p1_fdct_timing.tcl" "$signoff/"
    forward=1
fi
phy=0
if jq -e '.source_identity.p1_phy_reset_placement' "$campaign/paired/profile.json" >/dev/null; then
    install -m 0644 "$loadout/tests/prores-lt-functional/p4-address/audit_p4_phy_reset_placement.tcl" "$signoff/"
    phy=1
fi

container_signoff=/workspace"${signoff#"$workspace"}"
cat > "$signoff/run-in-container.sh" <<'SH'
set -euo pipefail
signoff=$1
base=$2
forward=$3
phy=$4
quartus=/opt/altera/quartus/bin
project=hawkeye_prores_av1_fit
trap 'printf "%s\n" "$?" > "$signoff/terminal-status"' EXIT
python3 - "$signoff/tests/prores-lt-functional/audit_timing.py" "$base" <<'PY'
from pathlib import Path
from runpy import run_path
import sys

if run_path(sys.argv[1])['verify_sources'](Path.cwd(), 'p1') != sys.argv[2]:
    raise SystemExit('The q116 fit sources do not match the replayed candidate.')
PY
"$quartus/quartus_sh" --flow compile "$project" > "$signoff/compile.log" 2>&1
status=0
python3 "$signoff/tests/prores-lt-functional/audit_timing.py" p1 . "$signoff/compile.log" \
    "$signoff/p1" --quartus-sta "$quartus/quartus_sta" --readback-operands > "$signoff/audit.log" 2>&1 || status=1
"$quartus/quartus_sta" -t "$signoff/audit_p1_coeff_timing.tcl" "$project" "$signoff/coeff-paths" \
    > "$signoff/coeff-audit.log" 2>&1 || status=1
"$quartus/quartus_sta" -t "$signoff/audit_p1_idct_timing.tcl" "$project" "$signoff/idct-paths" \
    > "$signoff/idct-audit.log" 2>&1 || status=1
if (( forward )); then
    "$quartus/quartus_sta" -t "$signoff/audit_p1_fdct_timing.tcl" "$project" "$signoff/fdct-paths" \
        > "$signoff/fdct-audit.log" 2>&1 || status=1
fi
if (( phy )); then
    "$quartus/quartus_sta" -t "$signoff/audit_p4_phy_reset_placement.tcl" "$project" "$signoff/phy-reset" \
        > "$signoff/phy-audit.log" 2>&1 || status=1
fi
python3 - "$signoff/p1/bound-audit.json" <<'PY' || status=1
import json
from pathlib import Path
import sys

receipt = json.loads(Path(sys.argv[1]).read_text())
if not (receipt['routed_timing_pass'] and receipt['named_timing_pass']):
    raise SystemExit('The exact q116 image failed routed or named timing.')
PY
exit "$status"
SH
"$guard" "$fit" /bin/bash "$container_signoff/run-in-container.sh" "$container_signoff" "$base" "$forward" "$phy"
