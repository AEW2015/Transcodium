py=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1
python_terra(){ taskset --cpu-list 6,7,14 nice -n 5 "$py" -B "$@"; }
