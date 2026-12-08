#!/usr/bin/bash
# Run once with an authenticated farm administrator after reviewing the bundle.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

readonly operator=${HAWKEYE_FARM_OPERATOR:?Set HAWKEYE_FARM_OPERATOR to the local bench account}
[[ "$operator" =~ ^[a-z_][a-z0-9_-]*$ ]]
getent passwd "$operator" >/dev/null
readonly bundle=/root/hawkeye-bench
readonly helper=$bundle/farm_bar0_smoke.py
readonly destination=/etc/sudoers.d/hawkeye-codec-bar0
readonly helper_sha=d29a4c72b20f4c38f915d6c6fc951b8be528e26a70a58caabb40a5150c755e80
readonly manifest_sha=cae00625f9eb68437e00130172790e8510cf9816f1eb2789167db428c75b8713
readonly binary_sha=87fe10c22f429b2d5e22de7e25a322a758348051f135211638a377930ee84e13

test "$(id -u)" = 0
test ! -L "$bundle"
case "$(stat -c '%u:%g:%a' -- "$bundle")" in
    0:0:700|0:0:755) ;;
    *) echo 'Expected a root-owned, non-writable HawkEye bundle directory' >&2; exit 1 ;;
esac
for path in "$helper" "$bundle/manifest.json" "$bundle/hawkeye-bar-replay"; do
    test ! -L "$path"
    test "$(stat -c '%u:%g:%a' -- "$path")" = 0:0:700
done
printf '%s  %s\n' "$helper_sha" "$helper" "$manifest_sha" "$bundle/manifest.json" \
    "$binary_sha" "$bundle/hawkeye-bar-replay" | sha256sum -c --strict
visudo -c -q

expires=$(date -u -d '+2 hours' +%Y%m%d%H%M%SZ)
draft=$(mktemp /etc/sudoers.d/.hawkeye-codec-bar0.XXXXXXXX)
trap 'rm -f -- "$draft"' EXIT
printf '%s ALL=(root) NOTAFTER=%s NOPASSWD: ' "$operator" "$expires" > "$draft"
printf '/usr/bin/python3 -IB %s info %s, ' "$helper" "$bundle" >> "$draft"
printf '/usr/bin/python3 -IB %s smoke %s --count 1, ' "$helper" "$bundle" >> "$draft"
printf '/usr/bin/python3 -IB %s smoke %s --count 6\n' "$helper" "$bundle" >> "$draft"
chmod 0440 "$draft"
visudo -cf "$draft"
# Publish without replacing an existing policy file supplied by an admin.
ln -- "$draft" "$destination"
if ! visudo -c -q; then
    rm -f -- "$destination"
    exit 1
fi
printf 'HawkEye BAR0 test grant installed for %s through %s UTC.\n' "$operator" "$expires"
