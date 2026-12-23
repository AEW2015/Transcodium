source ../../again/terra/env.sh
terra_cpu(){ taskset --cpu-list 1,2,8 nice -n 5 "$py" -B "$@"; }
