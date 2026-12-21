# Trial 111 V11d FPGA source

The historical Quartus project name is `hawkeye_prores_av1_fit`. The V11d configuration here produces H.265. It includes the Si5338 startup controller, DDR calibration and scratch tests, PCIe Gen3 ×1 endpoint, stream logic and registered write-credit logic. The project retains the names of the original RTL directories.

The source snapshot contains the synthesis files, includes, initialization data, pin locations, placement assignments and constraints used for seed 7. Only the nine absolute external file paths in the QSF were changed to relative paths. The seven IP parameter files are included. Generated Quartus databases, vendor HDL and IP output are excluded. Vendor notices and license terms apply.

For the published bitstream, see [SRAM programming options](../PROGRAMMING.md). The release converter in [v11d_svf.py](../tools/v11d_svf.py) accepts only the matched V11d SOF.

## Verify or stage

Run from this directory. Python 3.9 or later can check the snapshot without Quartus.

```sh
python3 -IB prepare.py
```

The routed build used Quartus Prime Pro 26.3.0 Build 114 with Arria 10 support. Put `qsys-generate` and `quartus_sh` on PATH. Supply `altera_reset_synchronizer.v` and `altera_std_synchronizer_nocut.v` from the matching licensed vendor sources in one directory. The reset synchronizer carries 26.1.1 revision metadata. Check the exact digests in [build.json](build.json). A different version may generate different sources.

```sh
python3 -IB prepare.py --vendor /path/to/synchronizers --out build
cd build
quartus_sh --flow compile hawkeye_prores_av1_fit -c hawkeye_prores_av1_fit
```

Use a new output directory. The staging script verifies the local inputs, copies the synchronizers, generates the IP and compares each QIP to the routed input digest. Stop and review any mismatch. The QIP digests cover the project descriptors only. The script neither programs a board nor verifies a new route. The published timing and hardware evidence applies only to the released SOF. A fresh fit from the relocated source has not been qualified.

The [test report](../RESULTS.md) includes narrow setup and hold margins and a PCIe reset coverage exception. Recheck all corners, constraints and device pairing after any rebuild. For an isolated arbiter check with Verilator, run `python3 -B ../tests/run_room.py .` in this source directory.
