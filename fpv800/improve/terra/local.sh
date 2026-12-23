# Source this in fpv800/improve/terra.
source ../../again/terra/env.sh
working=/tmp/fpv800-improve-1222
tuneF=$working/tuneF-g001c5q15e-full/F-480p30
tuneH=$working/tuneH-g001c5q15e-full/H-480p30
rx_python(){ taskset --cpu-list 1,2,8 nice -n 5 "$py" -B "$@"; }
