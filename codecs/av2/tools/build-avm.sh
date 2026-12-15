#!/usr/bin/env bash
# Build unmodified AVM with a portable software implementation. Optional
# AVM_IMAGE must already contain CMake, make, C/C++, Perl and Git.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$here/build"
cd "$here/build"
spec=https://av2.aomedia.org/v1.0.0
commit=966a7d7cd6fcf60360caf5dc413b2aeeb65e144d
while read -r digest name; do
    if [[ ! -e "$name" ]]; then
        url="$spec/attachments/$name"
        [[ $name != spec.html ]] || url="$spec/index.html"
        curl -fsSL --retry 3 "$url" -o "$name.part"
        echo "$digest  $name.part" | sha256sum --check
        mv "$name.part" "$name"
    fi
done < "$here/spec.sha256"
sha256sum --check "$here/spec.sha256"
if [[ ! -d avm ]]; then
    git clone --depth=1 --single-branch --branch v1.0.0 https://github.com/AOMediaCodec/avm.git avm
fi
if [[ $(git -C avm rev-parse HEAD) != "$commit" || -n $(git -C avm status --porcelain) ]]; then
    echo "Require clean stock AVM at $commit in $PWD/avm" >&2
    exit 1
fi
cp "$here/check_dc.c" .
if [[ -n ${AVM_IMAGE:-} ]]; then
    runner=(docker run --rm --network none --user "$(id -u):$(id -g)" --entrypoint sh
            --volume "$PWD:/av2" --workdir /av2 "$AVM_IMAGE")
else
    runner=(sh)
fi
"${runner[@]}" -ec '
    cmake -S avm -B bin -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DAVM_TARGET_CPU=generic -DCMAKE_BUILD_TYPE=Release
    cmake --build bin --target avmdec avmenc --parallel "$1"
    cc -O2 -DNDEBUG -std=c11 -Iavm -Ibin -Iavm/third_party/tensorflow check_dc.c bin/libavm.a -lm -o check_dc
    ./check_dc > dc.out
' sh "${JOBS:-4}"
python3 -B "$here/../verify/test_dc.py" --avm dc.out
(
    cd bin
    ./avmdec --help 2>&1 | grep -F "AOMedia Project AV2 Decoder 1.0.0"
    sha256sum avmdec | tee avmdec.sha256
    sha256sum avmenc | tee avmenc.sha256
    echo "$commit" > avm.commit
)
