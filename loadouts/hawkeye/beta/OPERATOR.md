# Operator setup for V11d

This supervised beta runs on one prepared x86-64 Linux host. It includes no flash update, boot service, permission grant or automated recovery. The Python API talks directly to `/dev/hawkeye0`. Only a trusted operator should prepare the host.

## Check the downloads

Choose one [SRAM programming method](PROGRAMMING.md). The openFPGALoader kit and standalone SVF have a separate `HawkEye-V11d-SVF.sha256` manifest. They use the same V11d configuration as the original SOF. Physical validation covered the SOF path.

Get the [release assets](https://github.com/AEW2015/Transcodium/releases/tag/v0.1.0-beta.2) in a new directory. For a complete download run `sha256sum -c SHA256SUMS`. For the tester ZIP alone, compare its digest with the release manifest. After extraction run `sha256sum -c SHA256SUMS` inside the extracted directory. The ZIP contains the notebook, CLI, wheel and tester instructions. The standalone notebook and wheel are identical copies.

| Component | Required value |
| --- | --- |
| Board | HawkEye Arria 10, 10AX048E4F29E3SG |
| FPGA | V11d seed 7, SRAM only, via `HawkEye-V11d.sof` or the corresponding `HawkEye-V11d.svf` |
| Root port | `0000:00:01.1` with ID `8086:1905` |
| Endpoint | `0000:02:00.0` with ID `1172:a149`, native and negotiated Gen3 ×1, BAR0 4 KiB |
| Kernel | `5.14.0-687.65.1.el9_8.x86_64` |
| Driver | `hawkeye.ko`, build ID `1f0fe336b797c0928e916244126029114eef9e47` |
| Client | Python 3.9 or later, `hawkeye-video` 0.1.0b2 |

## Prepare the board and host

1. Obtain exclusive handoff and enough authorized time for setup, testing and teardown. Verify the resident image, recovery target, live and cached PCI identities, topology, BAR, driver ownership and idle state. Stop on a missing or stale identity. Do not automatically rescan, rebind, reset, reboot or reprogram.
2. For an approved image change use the workstation USB-Blaster and the site's SRAM procedure. Keep the programming record with the SOF digest. The on-card identifier `e03a693e80dc59b3` covers only the start of the image ID. It cannot verify the complete SOF. The two measured cold starts needed an operator-controlled warm host reboot with the card powered after the factory image changed PCI identity. Verify enumeration and idle state again before binding.
3. Verify the module hash, kernel, site signing policy and current authorization. Use the site's approved installer. At claim, I/O decoding, memory decoding and bus mastering must be off. The mandatory module parameters are `image` and `sof` from the `base_id` and `sof_sha256` fields in [build.json](fpga/build.json), plus `valid_until` from the current operator grant in UTC Unix seconds. The module checks these values for consistency. They confer no authorization.
4. Check clock startup, both DDR calibrations and both startup memory tests over PCIe. Restrict the device to approved users. The optional [udev rule](driver/99-hawkeye.rules) grants group access. Raw ioctls accept arbitrary packets. Keep notebook access private and authenticated.
5. Provision the original `camera135.mov`, `bunny900.mov` and `minute1800.mov`, their matching `<stem>-reference.json` files and `tools/ffmpeg` and `tools/ffprobe` under `/opt/hawkeye-t111-fixed`. [The SDK](hawkeye/clips.py) pins reference and tool hashes. The optional load input is `~/hawkeye-trial111-notebooks/trial111-load-10min.mov`. These site-provided files are excluded from the release. Other MOV files are unsupported.
6. Check `python3 hawkeye.pyz status --json` from the extracted kit. Start with [one camera clip](README.md) when the operator releases the bench. Each job owns the card exclusively until close. A competing client receives `Busy`. The 108,000-frame allowance is shared between opens. A healthy parked device can resume without programming.
7. At teardown verify no owner, all submitted work drained, the stream parked, bus mastering disabled and no fault. Verify the agreed restoration state. On quarantine, stale identity, incomplete cleanup or uncertain ownership, stop and preserve the observations for the operator.

## Build and test offline

From this directory with Python, a C compiler and Linux headers installed, run the following without a board.

```sh
python3 -B -m unittest discover -s tests
python3 -IB tests/run_driver.py --sanitize
python3 -IB fpga/prepare.py
(cd driver && sha256sum -c SHA256SUMS)
```

The [GPL-2.0-only driver source](driver/COPYING) includes the paired build header. In a separate source copy with matching kernel development files, build with `make -C "/lib/modules/$(uname -r)/build" M="$PWD/driver" modules`. To build a wheel use `python3 -m pip wheel --no-deps .`. Neither build installs a driver. A changed module build ID or FPGA image requires a new pairing and hardware review. See the [FPGA notes](fpga/README.md) and [measured limits](RESULTS.md).
