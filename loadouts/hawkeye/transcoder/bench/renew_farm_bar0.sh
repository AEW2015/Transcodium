#!/usr/bin/bash
# Renew the expired scoped grant after authenticating as a farm administrator.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

readonly operator=${HAWKEYE_FARM_OPERATOR:?Set HAWKEYE_FARM_OPERATOR to the local bench account}
readonly previous_expiry=${HAWKEYE_PREVIOUS_GRANT_EXPIRY:?Set HAWKEYE_PREVIOUS_GRANT_EXPIRY to the current grant expiry}
[[ "$operator" =~ ^[a-z_][a-z0-9_-]*$ ]]
getent passwd "$operator" >/dev/null
[[ "$previous_expiry" =~ ^[0-9]{14}Z$ ]]
readonly bundle=/root/hawkeye-bench
readonly helper=$bundle/farm_bar0_smoke.py
readonly policy=/etc/sudoers.d/hawkeye-codec-bar0
readonly helper_sha=d29a4c72b20f4c38f915d6c6fc951b8be528e26a70a58caabb40a5150c755e80
readonly manifest_sha=cae00625f9eb68437e00130172790e8510cf9816f1eb2789167db428c75b8713
readonly binary_sha=87fe10c22f429b2d5e22de7e25a322a758348051f135211638a377930ee84e13

grant() {
    printf '%s ALL=(root) NOTAFTER=%s NOPASSWD: ' "$operator" "$1"
    printf '/usr/bin/python3 -IB %s info %s, ' "$helper" "$bundle"
    printf '/usr/bin/python3 -IB %s smoke %s --count 1, ' "$helper" "$bundle"
    printf '/usr/bin/python3 -IB %s smoke %s --count 6\n' "$helper" "$bundle"
}

test "$(id -u)" = 0
test -d "$bundle"
test ! -L "$bundle"
case "$(stat -c '%u:%g:%a' -- "$bundle")" in
    0:0:700|0:0:755) ;;
    *) echo 'Expected the root-owned HawkEye bundle' >&2; exit 1 ;;
esac
for path in "$helper" "$bundle/manifest.json" "$bundle/hawkeye-bar-replay"; do
    test -f "$path"
    test ! -L "$path"
    test "$(stat -c '%u:%g:%a' -- "$path")" = 0:0:700
done
test -f "$policy"
test ! -L "$policy"
test "$(stat -c '%u:%g:%a' -- "$policy")" = 0:0:440
cmp -s -- "$policy" <(grant "$previous_expiry") || {
    echo 'The farm policy differs from the original scoped HawkEye grant' >&2
    exit 1
}
printf '%s  %s\n' "$helper_sha" "$helper" "$manifest_sha" "$bundle/manifest.json" \
    "$binary_sha" "$bundle/hawkeye-bar-replay" | sha256sum -c --strict
visudo -c -q

expiry=$(date -u -d '+2 hours' +%Y%m%d%H%M%SZ)
draft=$(mktemp /etc/sudoers.d/.hawkeye-codec-bar0.XXXXXXXX)
backup=$(mktemp /etc/sudoers.d/.hawkeye-codec-bar0.XXXXXXXX)
trap 'rm -f -- "$draft" "$backup"' EXIT
cp --preserve=all -- "$policy" "$backup"
grant "$expiry" > "$draft"
chmod 0440 "$draft"
visudo -cf "$draft"
mv -T -- "$draft" "$policy"
if ! visudo -c -q; then
    mv -T -- "$backup" "$policy"
    exit 1
fi
printf 'HawkEye BAR0 test grant renewed for %s through %s UTC.\n' "$operator" "$expiry"
