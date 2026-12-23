#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export MALLOC_ARENA_MAX=1
ulimit -s 1024
ulimit -v 262144
exec taskset -c 2 python3 -B verify.py
