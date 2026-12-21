#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Usage: %s CAMPAIGN_DIRECTORY\n' "${0##*/}" >&2
    exit 2
fi

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
workspace=$(realpath "${HAWKEYE_QUARTUS_WORKSPACE:-$HOME/quartus26-mcp-demos}")
guard=${HAWKEYE_QUARTUS_GUARD:-$HOME/.local/bin/hawkeye-quartus-guard}
campaign=$(realpath "$1")
case "$campaign/" in
    "$workspace/"*) ;;
    *) printf 'The campaign must be in the Quartus workspace.\n' >&2; exit 2 ;;
esac
fit="$campaign/candidate/fit-project"
model="$campaign/candidate/model-project"
base=$(jq -er '.base_id' "$campaign/candidate/result.json")
measured_hip=$(jq -er '.base_id_preimage.p4_current_hip_targets // [] | join(" ")' "$fit/preparation.json")
storage_audit=$(jq -er '.base_id_preimage.p4_read_window_audit_sha256 // ""' "$fit/preparation.json")
phy_reset_profile=$(jq -er '.base_id_preimage.p4_phy_reset_timing_profile // ""' "$fit/preparation.json")
completion_cal_audit=$(jq -er '.base_id_preimage.p4_completion_calibration_audit_sha256 // ""' "$fit/preparation.json")
fit_hash=$(sha256sum "$fit/preparation.json" | cut -d' ' -f1)
model_hash=$(sha256sum "$model/preparation.json" | cut -d' ' -f1)
jq -e --arg fit "$fit_hash" --arg model "$model_hash" '
    .preparation_sha256 == {"fit-project": $fit, "model-project": $model} and
    .physical_hardware == false
' "$campaign/candidate/result.json" >/dev/null
jq -e --arg base "$base" --arg prep "$model_hash" '
    .base_id == $base and .candidate_preparation_sha256 == $prep and
    .physical_hardware == false and .frames == 6 and .distinct_source_pictures == 6 and
    .fps_first_to_last > 30 and .misses_50ms == 0
' "$campaign/six/result.json" >/dev/null
if [[ -n $storage_audit ]]; then
    jq -e '
        .base_id_preimage.p4_read_window_storage_sha256 as $read |
        .base_id_preimage.p4_h2c_bar_descriptor_sha256 as $h2c |
        ($read | test("^[0-9a-f]{64}$")) and ($h2c | test("^[0-9a-f]{64}$")) and
        .direct_files["prepared/emif/hawkeye_emif_read_window.sv"] == $read and
        .direct_files["prepared/native_dma/hawkeye_dma_h2c_bar.sv"] == $h2c
    ' "$fit/preparation.json" >/dev/null
    if [[ $(sha256sum "$here/audit_c8_read_window_storage.tcl" | cut -d' ' -f1) != "$storage_audit" ]]; then
        printf 'The P4 storage timing audit differs from the candidate binding.\n' >&2
        exit 2
    fi
fi
if jq -e '.base_id_preimage | has("p4_completion_calibration_sha256")' "$fit/preparation.json" >/dev/null ||
    [[ -n $completion_cal_audit ]]; then
    jq -e '
        .direct_files as $files | .base_id_preimage.p4_completion_calibration_sha256 as $sources |
        ($sources | keys) == ["prepared/emif/hawkeye_codec_emif.sv", "prepared/native_dma/hawkeye_dma_h2c.sv"] and
        all($sources | to_entries[]; (.value | test("^[0-9a-f]{64}$")) and $files[.key] == .value)
    ' "$fit/preparation.json" >/dev/null
    if [[ $(sha256sum "$here/audit_c8_completion_calibration.tcl" | cut -d' ' -f1) != "$completion_cal_audit" ]]; then
        printf 'The P4 completion and calibration timing audit differs from the candidate binding.\n' >&2
        exit 2
    fi
fi
if [[ -n $phy_reset_profile && $phy_reset_profile != local-native ]]; then
    printf 'Unrecognized Bank A reset timing profile.\n' >&2
    exit 2
fi

signoff="$campaign/signoff"
if [[ -e "$signoff/compile.log" ]]; then
    printf 'This candidate already has a compile transcript.\n' >&2
    exit 2
fi
tests="$signoff/tests/prores-lt-functional"
for source in audit_timing.py p1-readback/audit_run_prefix.tcl p4-address/audit_p4_native.tcl \
    p4-address/audit_c8_hip_captures.tcl p4-address/audit_c8_release.tcl p4-address/audit_p4_phy_reset_placement.tcl; do
    install -D -m 0644 "$here/../$source" "$tests/$source"
done
if [[ -n $storage_audit ]]; then
    install -D -m 0644 "$here/audit_c8_read_window_storage.tcl" "$tests/p4-address/audit_c8_read_window_storage.tcl"
fi
if [[ -n $completion_cal_audit ]]; then
    install -D -m 0644 "$here/audit_c8_completion_calibration.tcl" "$tests/p4-address/audit_c8_completion_calibration.tcl"
fi

cat > "$signoff/run-in-container.sh" <<'SH'
set -euo pipefail
signoff=$1
base=$2
measured_hip=$3
storage_audit=$4
phy_reset_profile=$5
completion_cal_audit=$6
quartus=/opt/altera/quartus/bin
project=hawkeye_prores_av1_fit
tests="$signoff/tests/prores-lt-functional"
trap 'printf "%s\n" "$?" > "$signoff/terminal-status"' EXIT
python3 - "$tests/audit_timing.py" "$base" <<'PY'
from pathlib import Path
from runpy import run_path
import sys

if run_path(sys.argv[1])['verify_sources'](Path.cwd(), 'p4') != sys.argv[2]:
    raise SystemExit('The P4 fit sources do not match the replayed candidate.')
PY
"$quartus/quartus_sh" --flow compile "$project" > "$signoff/compile.log" 2>&1
status=0
python3 "$tests/audit_timing.py" p4 . "$signoff/compile.log" "$signoff/p4" \
    --quartus-sta "$quartus/quartus_sta" > "$signoff/audit.log" 2>&1 || status=1
for audit in p4-address/audit_c8_hip_captures p1-readback/audit_run_prefix \
    p4-address/audit_c8_release p4-address/audit_p4_phy_reset_placement; do
    name=${audit##*/}
    extra=()
    if [[ $name == audit_c8_hip_captures && -n $measured_hip ]]; then
        extra+=("$measured_hip")
    elif [[ $name == audit_c8_release && " $measured_hip " == *" pcie|shared_rx_capture.error_q "* ]]; then
        extra+=(shared)
    elif [[ $name == audit_p4_phy_reset_placement && -n $phy_reset_profile ]]; then
        extra+=("$phy_reset_profile")
    fi
    "$quartus/quartus_sta" -t "$tests/$audit.tcl" "$project" "$signoff/$name" "${extra[@]}" \
        > "$signoff/$name.log" 2>&1 || status=1
done
if [[ -n $storage_audit ]]; then
    audit="$tests/p4-address/audit_c8_read_window_storage.tcl"
    "$quartus/quartus_sta" -t "$audit" "$project" "$signoff/audit_c8_read_window_storage" \
        > "$signoff/audit_c8_read_window_storage.log" 2>&1 || status=1
    "$quartus/quartus_sta" -t "$audit" "$project" "$signoff/audit_c8_h2c_descriptor" h2c-descriptor \
        > "$signoff/audit_c8_h2c_descriptor.log" 2>&1 || status=1
fi
if [[ -n $completion_cal_audit ]]; then
    "$quartus/quartus_sta" -t "$tests/p4-address/audit_c8_completion_calibration.tcl" "$project" \
        "$signoff/audit_c8_completion_calibration" > "$signoff/audit_c8_completion_calibration.log" 2>&1 || status=1
fi
python3 - "$signoff" <<'PY' || status=1
from csv import DictReader
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
receipt = json.loads((root / 'p4/bound-audit.json').read_text())
with (root / 'audit_c8_hip_captures/clock-pair-failing.tsv').open() as report:
    failures = list(DictReader(report, delimiter='\t'))
if not (receipt['routed_timing_pass'] and receipt['named_timing_pass'] and not failures):
    raise SystemExit('The exact P4 image failed routed, named, or related HIP timing.')
PY
exit "$status"
SH

container_signoff=/workspace"${signoff#"$workspace"}"
"$guard" "$fit" /bin/bash "$container_signoff/run-in-container.sh" "$container_signoff" "$base" \
    "$measured_hip" "$storage_audit" "$phy_reset_profile" "$completion_cal_audit"
