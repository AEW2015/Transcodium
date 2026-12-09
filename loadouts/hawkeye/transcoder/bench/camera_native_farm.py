#!/usr/bin/env python3
"""Generate an exact native camera bundle from the tracked farm templates."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest
import json
from pathlib import Path
import re
from shutil import copyfile
from struct import Struct


HERE = Path(__file__).resolve().parent
NATIVE = HERE / "native_dma"
HOST = NATIVE / "slots/host"
KERNEL = "5.14.0-687.65.1.el9_8.x86_64"
CHECKS = ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width")
WIDE_AV1_PROFILE = "progressive-wide-av1"
WIDE_AV1_FIRMWARE = "prores-lt-av1-wide-6.hwp"
WIDE_AV1_CAPABILITIES = "0x00800002"
WIDE_AV1_Q118_SUSTAINED = "progressive-wide-av1-q118-60"
WIDE_AV1_Q116_SUSTAINED = "progressive-wide-av1-q116-60"
WIDE_AV1_Q116_FULL = "progressive-wide-av1-q116-135"
SUSTAINED_WIDE_AV1_VARIANTS = (WIDE_AV1_Q118_SUSTAINED, WIDE_AV1_Q116_SUSTAINED)
COMPACT_WIDE_AV1_VARIANTS = (*SUSTAINED_WIDE_AV1_VARIANTS, WIDE_AV1_Q116_FULL)
FULL_CLIP_PICTURES = 135
FULL_CLIP_COMMAND_SECONDS = 5
WIDE_AV1_VARIANTS = {
    WIDE_AV1_PROFILE: (WIDE_AV1_CAPABILITIES, WIDE_AV1_FIRMWARE, "-wide"),
    "progressive-wide-av1-q118": ("0x00800003", "prores-lt-av1-q118-wide-6.hwp", "-wide-q118"),
    "progressive-wide-av1-q116": ("0x00800003", "prores-lt-av1-q116-wide-6.hwp", "-wide-q116"),
    WIDE_AV1_Q118_SUSTAINED: ("0x00800003", "prores-lt-av1-q118-wide-60.hwp", "-wide-q118"),
    WIDE_AV1_Q116_SUSTAINED: ("0x00800003", "prores-lt-av1-q116-wide-60.hwp", "-wide-q116"),
    WIDE_AV1_Q116_FULL: ("0x00800003", "prores-lt-av1-q116-wide-135.hwp", "-wide-q116"),
}


def fixed_release_count(host):
    if host["group"] == FULL_CLIP_PICTURES or host.get("profile_variant") == WIDE_AV1_Q116_SUSTAINED:
        return host["release_count"]
    return None


@dataclass(frozen=True)
class Profile:
    suffix: str
    source_dir: str
    fixture: str
    seconds: tuple[int, ...]
    persona: int
    group: int
    compact: bool
    allowed_base: str
    module_sha: str
    build_id: str
    artifact_limit_mib: int
    fps: int = 32
    explicit_gop_flags: bool = False
    release_count: int | None = None

    @property
    def firmware_layout(self):
        return Struct(f"<8s{self.group * 2}I"), b"HWPFX001"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def render(template, changes):
    text = template.read_text()
    for old, new in changes:
        require(text.count(old) == 1, f"fixed farm template anchor changed: {old}")
        text = text.replace(old, new)
    return text


def timing_pass(sof, receipt, profile):
    report = sof.with_suffix(".sta.summary")
    metadata = json.loads(receipt.read_text())
    prepared = json.loads((sof.parent.parent / "preparation.json").read_text())
    require(sof.suffix == ".sof" and sof.stat().st_size > 0 and
            prepared["expected_base_id"] == metadata["base_id"] == profile.allowed_base and
            metadata["routed_timing_pass"] is metadata["named_timing_pass"] is True and
            metadata["sof_sha256"] == digest(sof) and metadata["sta_summary_sha256"] == digest(report),
            "the exact fitted image and complete timing eligibility are required")
    host = json.loads((Path(profile.source_dir) / "host-source.json").read_text())
    require(host["minimum_configured_read_request_bytes"] == prepared.get("minimum_configured_read_request_bytes", 128),
            "the host module does not check the same PCIe read request boundary")
    results = {}
    text = report.read_text()
    for name in CHECKS:
        values = re.findall(rf"^Type\s+: {name} '[^']+'\nSlack\s+: (-?\d+\.\d+)", text, re.M)
        require(values and min(map(float, values)) >= 0, f"selected image fails routed {name}")
        results[name] = min(map(float, values))
    return results


def host_wrapper(profile, firmware_hash):
    return render(HOST / "farm_duplex_capture.py", (
        ("/root/hawkeye-paced-duplex", f"/root/{profile.suffix}"),
        ("91c3c3f659ccd02e7d2002ab5643588e42ddcc47a7fb880abf7abc22bed062ca", profile.module_sha),
        ("a96e949ecb908fabd52425cb6e715846e1e667cf0c1604da81784593854f3132", firmware_hash),
        ("hawkeye-payload/paced-a96e949ecb908fab/prores-av1-6.hwp", f"hawkeye/{profile.fixture}"),
        ("bddbfbe0d922a03f8f80f9282843674f0bb834cb", profile.build_id),
        (', "paced_duplex=1"]', "]"),
        ('sys.argv[1:] in (["--seconds", "3"], ["--seconds", "600"])',
         f"sys.argv[1:] == ['--seconds', '{profile.seconds[0]}']"),
        ("use the installed root command for exactly three or 600 seconds", "use the exact installed camera command"),
        ("        require((paced.MODULE_STATE / \"parameters/paced_duplex\").read_text().strip() == \"Y\",\n"
         '                "loaded module did not enable duplex pacing")\n', ""),
    ))


def capture_helper(profile, host):
    layout, _ = profile.firmware_layout
    changes = [
        (" <= 8 * 1024 * 1024,", f" <= {profile.artifact_limit_mib} * 1024 * 1024,"),
        ("GROUP_PICTURES = 6", f"GROUP_PICTURES = {profile.group}"),
        ('FIRMWARE_HEADER = Struct("<8s6I6I")', f"FIRMWARE_HEADER = Struct({layout.format!r})"),
        ('seconds in range(3, 601, 3), "duration must be a multiple of three seconds from 3 through 600"',
         f'seconds == {profile.seconds[0]}, "duration differs from the fixed camera campaign"'),
        ("choices=range(3, 601, 3)", f"choices={profile.seconds!r}"),
    ]
    if profile.release_count is not None:
        changes.extend((
            ("count = seconds * PACING_FPS", f"count = {profile.release_count}"),
            ("count == seconds * PACING_FPS", f"count == {profile.release_count}"),
        ))
    if profile.compact:
        changes.extend((
            ('CAPTURE_HEADER = Struct("<8sIIQQ")', 'CAPTURE_HEADER = Struct("<8sIIIIIQQII32s")'),
            ('FRAME_HEADER = Struct("<II4Q")', 'FRAME_HEADER = Struct("<IIIII5Q32s")'),
            ("count // GROUP_PICTURES * sum(sizes[GROUP_PICTURES:])", "sum(sizes[GROUP_PICTURES:])"),
            ("magic, count, group, start_ns, drained_ns = CAPTURE_HEADER.unpack_from(capture)",
             "magic, fps, count, group, persona, generation, start_ns, drained_ns, epoch, outstanding, fixture = "
             "CAPTURE_HEADER.unpack_from(capture)\n"
             "    require((fps, persona, generation, epoch, outstanding, fixture.hex()) == "
             f"(32, {profile.persona}, 1, 0, 0, {host['manifest_sha256']!r}), \"unexpected compact capture identity\")"),
            ('magic == b"HWPTR001" and', 'magic == b"HWPPCM01" and'),
        ))
    return render(NATIVE / "farm_paced_capture.py", changes)


def installer(profile, hashes, permit, expiry):
    datetime.strptime(expiry, "%Y%m%d%H%M%SZ")
    seconds, = profile.seconds
    return render(HOST / "install_farm_duplex.py.in", (
        ("/root/hawkeye-paced-duplex", f"/root/{profile.suffix}"),
        ("/etc/sudoers.d/hawkeye-paced-duplex", f"/etc/sudoers.d/{profile.suffix}"),
        ('FIRMWARE = Path("hawkeye-payload/paced-a96e949ecb908fab")', 'FIRMWARE = Path("hawkeye")'),
        ('FIXTURE = "prores-av1-6.hwp"', f'FIXTURE = "{profile.fixture}"'),
        (" <= 8 * 1024 * 1024,", f" <= {profile.artifact_limit_mib} * 1024 * 1024,"),
        ("@@DIGESTS@@", repr(hashes)), ("@@PERMIT@@", repr(permit)),
        ('expiry = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y%m%d%H%M%SZ")',
         f"expiry = {expiry!r}\n"
         '    require(datetime.now(timezone.utc).strftime("%Y%m%d%H%M%SZ") < expiry, "the camera grant expired")'),
        ('    text = f"{operator} ALL=(root) NOTAFTER={expiry} NOPASSWD: {COMMAND} --seconds 3, {COMMAND} --seconds 600\\n"',
         f'    text = f"{{operator}} ALL=(root) NOTAFTER={{expiry}} NOPASSWD: {{COMMAND}} --seconds {seconds}\\n"'),
        ('if args.grant_operator:\n        require(re.fullmatch',
         "if args.grant_operator:\n        require(args.grant_operator == 'farmer', 'the camera grant is for farmer')\n"
         "        require(re.fullmatch"),
        ("for seconds in (3, 600):", f"for seconds in ({seconds},):"),
    ))


def package(profile, image, timing, module, output, expiry):
    minima = timing_pass(image, timing, profile)
    firmware = Path(profile.source_dir) / profile.fixture
    host = json.loads((firmware.parent / "host-source.json").read_text())
    firmware_sha = digest(firmware)
    require(firmware_sha == host["sources"][firmware.name] and digest(module) == profile.module_sha,
            "the exact reviewed firmware and farm module are required")
    permit = {"kernel_release": KERNEL, "module_sha256": profile.module_sha, "module_build_id": profile.build_id,
              "firmware_sha256": firmware_sha, "sof_sha256": digest(image), "routed_timing_pass": True,
              "routed_timing_receipt_sha256": digest(timing), "base_id": profile.allowed_base, "timing_min_ns": minima,
              "minimum_configured_read_request_bytes": host["minimum_configured_read_request_bytes"]}
    if profile.release_count is not None:
        require(json.loads(timing.read_text()).get("release_count") == host["release_count"] == profile.release_count,
                "the exact release count must be bound to the timing receipt")
        permit["release_count"] = profile.release_count
    output.mkdir()
    for origin, name in ((module, "hawkeye_native_diag.ko"), (firmware, firmware.name), (timing, "timing-receipt.json"),
                         (HERE / "farm_bar0_smoke.py", "farm_bar0_smoke.py"),
                         (NATIVE / "farm_payload_smoke.py", "farm_payload_smoke.py")):
        copyfile(origin, output / name)
    (output / "build.json").write_text(json.dumps(permit, indent=2, sort_keys=True) + "\n")
    (output / "farm_duplex_capture.py").write_text(host_wrapper(profile, firmware_sha))
    (output / "farm_paced_capture.py").write_text(capture_helper(profile, host))
    hashes = {path.name: digest(path) for path in sorted(output.iterdir())}
    (output / "install_farm_native.py").write_text(installer(profile, hashes, permit, expiry))
