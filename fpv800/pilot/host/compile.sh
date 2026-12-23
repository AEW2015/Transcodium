#!/usr/bin/env bash
# Run only inside the build container created by build.sh.
set -euo pipefail
[[ $PWD == /work && -f /out/targets.json && /work/lpc7.c -ef /out/driver/lpc7.c ]]
umask 022
make -j1 KDIR=/usr/src/linux-headers-7.0.0-48-generic CC=x86_64-linux-gnu-gcc W=1 all
modinfo ./lpc7.ko > /out/modinfo.txt
cd /out
gcc -std=c11 -Wall -Wextra -Werror -I/work abi.c -o abi
./abi > abi.json
cd /out/fpv800
# Match historical source basenames, which are present in each ELF symbol table.
tool=(g++ -std=c++17 -O3 -Wall -Wextra -Werror -fPIC -shared)
mkdir -p B/build D/fast/build
ln -s /out/fpv800/B/camera_area.cpp /tmp/src.cpp
g++ -O3 -mavx2 -ffp-contract=off -fno-math-errno -fPIC -shared /tmp/src.cpp -o B/build/camera_area.so
ln -sfn /out/fpv800/D/fast/build/tiler640.cpp /tmp/src.cpp
"${tool[@]}" -msse2 /tmp/src.cpp -o D/fast/build/tiler.so
ln -sfn /out/fpv800/duel/terra/condition.cpp /tmp/src.cpp
"${tool[@]}" -mavx2 /tmp/src.cpp -o duel/terra/condition.so
ln -sfn /out/fpv800/pilot/terra/filter.cpp /tmp/src.cpp
"${tool[@]}" -mavx2 /tmp/src.cpp -o pilot/terra/filter.so
"${tool[@]}" -DREFERENCE /tmp/src.cpp -o pilot/terra/oracle.so
(cd duel/sol && g++ -std=c++17 -O3 -mavx2 -ffile-prefix-map=/out=. -fPIC -shared detail.cpp -o detail.so)
(cd again/sol/vector && g++ -std=c++17 -O3 -mavx2 -Wall -Wextra -ffile-prefix-map=/out=. -fPIC -shared filter.cpp -o filter-avx2.so)
(cd pilot/bench && g++ -std=c++17 -O3 -mavx2 -fPIC -shared filter.cpp -o filter.so)
cd /out
python3 -IB fpv800/pilot/bench/limit.py
python3 -IB verify.py
