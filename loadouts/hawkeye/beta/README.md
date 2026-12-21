# HawkEye H.265 V11d

[Get the tester kit](https://github.com/AEW2015/Transcodium/releases/download/v0.1.0-beta.2/HawkEye-V11d.zip) · [Operator setup](OPERATOR.md) · [Results and limits](RESULTS.md) · [Quartus source](fpga) · [Linux driver](driver)

Use the Linux computer with the HawkEye card. The supplied notebook runs there even when you open JupyterLab from another computer. No device address, cable selection, programming tool, or queue is part of a job.

**A prepared host is required.** The operator supplies the matching driver, SRAM image, approved clips, reference files, tools and a current test window. This branch contains the paired 0.1.0b2 source. For the quickest start, download and extract `HawkEye-V11d.zip` on that host. The examples below use the extracted folder.

Operators preparing a cold board can choose [Quartus, openFPGALoader or SVF](PROGRAMMING.md). Skip programming when the correct image is already resident.

## First clip

1. Open **HawkEye.ipynb** in the extracted folder. Run the first two code cells to see status and check a clip. Start with `camera`.
2. Choose a new output name ending in `.mp4`. Keep the notebook in the extracted folder.
3. Once the operator releases the card and status says **READY**, set `operation = "encode"` in the third code cell and run the job cell. Wait for **Saved** before opening the file. Another job can start after this one finishes.

### From the terminal

Run in the extracted folder with Python 3.9 or newer on Linux. The included command-line program needs no installation.

```sh
python3 hawkeye.pyz status
python3 hawkeye.pyz samples
python3 hawkeye.pyz check camera
python3 hawkeye.pyz encode camera first.mp4
```

For Python projects, install the supplied wheel in your environment with `python3 -m pip install --no-index ./hawkeye_video-*.whl`. The same commands then work as `hawkeye status`, `hawkeye encode bunny demo.mp4`, and so on. Add `--json` after a command for structured output. Exit codes are 0 for success, 1 for a failed job, 2 for invalid command syntax, 3 for unavailable status or a busy job, and 130 for an interrupt.

### From Python

```python
from pathlib import Path
import hawkeye as hk

print(hk.status().message)
clip = hk.check("camera")  # works without the card on the prepared host
print(clip.frames, clip.duration_seconds)

def show(event):
    print("\r" + str(event).ljust(110), end="", flush=True)

for name in ("camera", "bunny", "minute"):
    try:
        result = hk.encode(hk.sample(name), Path(f"{name}.mp4"), progress=show)
        print(f"\nSaved {result.output} in {result.total_seconds:.1f}s")
    except hk.HawkEyeError as error:
        print(f"\n{error.code}  {error}")
        break
```

Each call opens the card directly, verifies every returned picture, and releases it. Separate Python processes can take turns. If another process owns the card, the new call raises `hk.Busy` immediately. There is no background worker. Never fork a process while it owns the device.

### Samples

| Name | Playback | Sound | Operation |
|---|---:|---|---|
| camera | 4.5 s | Yes | MP4 |
| bunny | 30 s | Yes | MP4 |
| minute | 60 s | No | MP4 |
| load | 10 min | No | Verify and discard |

Only the approved MOV files or byte-identical copies are supported for encoding. The output is 1920 × 1080 HEVC in MP4 with AAC audio when present. The host checks input, packages video, handles audio and verifies the result. The FPGA encodes the video. Output names are exclusive. Use a local folder with room for temporary files. Existing files are never overwritten.

### Load test

The load option always uses the prepared ten-minute video. It ignores the clip and output names. It verifies each returned picture and discards the video. One pass consumes 18,000 frames. For a new connection on every pass, leave the third cell in check mode, set the number of jobs in the last code cell, and run that cell. Check remaining frames first. Use one method per test to avoid running loads twice.

Run only within the operator's approved scope. `hk.check("load")` reads and verifies the entire ten-minute job without the card. The stitched file is about 21 GB, so the check can take time. The job checks it again at startup.

```python
result = hk.load(repeat=2, progress=show)
print(f"\n{result.frames:,} verified frames, {result.total_seconds:.1f}s elapsed")
```

The CLI equivalent is `python3 hawkeye.pyz load --repeat 2`. A pass represents ten minutes of source video. It runs as fast as the card and host allow. This test exercised one and two passes per open. The API can request up to six passes per open when the shared allowance permits. The 108,000-frame test allowance includes earlier jobs. Six passes require the full allowance. Use `hk.status().remaining` to check. The workload keeps no video output. To test reopening, use separate calls in a loop.

### What progress means

During input checks, progress shows how much of the input has been read for verification. During encoding, the counter shows verified FPGA completions. The live frame rate and ETA cover the encode loop. The final `encode_fps` includes opening, draining and closing the card. `total_seconds` also includes file checks and packaging. Host CPU seconds count the Python process and its completed children, including other work in the same notebook kernel. They can exceed elapsed time. Neither value measures FPGA utilization. A full bar can precede the final file and audio checks.

Return `False` from a progress callback to cancel or use Ctrl+C / Interrupt Kernel. Wait for cleanup before starting another job. A cancellation may consume already submitted frames. Check status before retrying. Do not retry if cleanup could not be verified.

### If something stops

| Message | What to do |
|---|---|
| Busy | Wait for the current owner to finish. No job is queued. |
| Already exists | Choose a fresh filename. |
| Input or runtime | Use an original sample on the prepared host. |
| Expired, window or capacity | Ask the operator to check the remaining allowance. |
| Absent, driver, permission or incompatible | Confirm you are running on the prepared host. Send the operator the status report. |
| Stale, unsafe, timeout, mismatch, fault, startup failed, cleanup or quarantined | Stop. Share the error and job name with the operator. Do not reset or retry the card. |

For support, copy the result of `python3 hawkeye.pyz status --json`. Keep private video and credentials out of support reports.
