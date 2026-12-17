#!/usr/bin/env python3
"""Simulation-only key quantizer overlay for a private copy of cam8 detail.

The CPR8 layout stays unchanged. Call install(q) once in the replay process
before parsing packets, and record the selected key qindex in test metadata.
Inter pictures retain Q128. Both key variants use frozen context 1.
"""
import argparse
import importlib.util
from pathlib import Path


HERE = Path(__file__).resolve().parent
CAMERA = HERE.parents[2]
SHIFTS = {104: 1, 128: 2}


def install(q, adaptive=False):
    """Bind only the simulated detail packets to the chosen key quantizer."""
    if q not in SHIFTS:
        raise ValueError("Expected key qindex 104 or 128")
    import av2_packet
    import cam8
    import dual_capture

    # A private module gives this experiment an independent frame header cache.
    # Keep QINDEX, the normal camera packetizer and the hardware profiles intact.
    spec = importlib.util.spec_from_file_location("_drone_packet", av2_packet.__file__)
    packetizer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packetizer)
    packetizer.QINDEX = q
    original = cam8.packet_for_profile

    def packet_for_profile(tile, index, profile):
        if profile == cam8.PROFILE_DETAIL:
            return packetizer.packet(tile, index, ac=True, motion=True, adaptive=adaptive)
        return original(tile, index, profile)

    # Parser resolves cam8's global at call time. The independent packet check
    # in dual_capture imported its own binding, which must also follow this run.
    cam8.packet_for_profile = packet_for_profile
    dual_capture.packet_for_profile = packet_for_profile


def stage(folder, q):
    """Patch the Q80/Q128 frozen-CDF RTL in an isolated probe directory."""
    shift = SHIFTS[q]
    folder = Path(folder).resolve(strict=True)
    if folder.parts[-2:] != ('probe', 'rtl'):
        raise ValueError("Pass a private copy of the staged RTL")
    updates = {}

    def edit(name, replacements):
        file = folder/f'av2_{name}.sv'
        if file.is_symlink() or file.stat().st_nlink != 1:
            raise ValueError(f'Expected private file {file}')
        rtl = file.read_text()
        for before, after in replacements:
            if rtl.count(before) != 1:
                raise ValueError(f'Unexpected {file.name} around {before!r}')
            rtl = rtl.replace(before, after)
        updates[file] = rtl

    # Coefficient context 1 applies to 91..140. Intra uses distinct Y and
    # U skip rows and the intra luma EOB row (already in av2_ac_tables).
    q1 = ('wire q1 = MOTION && !key;', "wire q1 = 1'b1;")
    edit('syntax', [
        q1,
        ('key ? 18946 :', 'key ? 31362 :'),
        ('u_ctx == 0 ? 5170 : u_ctx == 1 ? 12844 : 22336',
         'u_ctx == 0 ? 5031 : u_ctx == 1 ? 16054 : 27047'),
        ('key ? 321 :', 'key ? 790 :'),
        ('Q80 keys', f'Q{q} keys'),
    ])
    edit('ac_symbols', [q1])

    # Shift the sign-extended lane instead of the narrow coefficient or the
    # 14-bit TAP*49 factor. Inverse row arithmetic stays in the Q80 domain.
    edit('ac_inverse', [
        ('8-bit Q80', f'8-bit Q{q}'),
        ('sample <= row[slot[2:0]];', f'sample <= row[slot[2:0]] <<< {shift};'),
    ])
    # At Q104/Q128 chroma DC is lossy. Use decoded 8x8 DC edges for subsequent
    # intra predictions and the same values for future inter predictors.
    uv = f"""    wire [15:0] reconstructed_uv;
    for (genvar component=1; component<3; component++) begin : key_chroma
        wire signed [18:0] dq = $signed(levels[11*component+:11]) * 19'sd{49 << shift};
        wire signed [18:0] base = $signed({{11'b0,pred[8*component+:8]}});
        wire signed [18:0] decoded = base + ((dq + 19'sd32) >>> 6);
        assign reconstructed_uv[8*(component-1)+:8] =
            decoded < 0 ? 8'd0 : decoded > 255 ? 8'd255 : decoded[7:0];
    end
"""
    edit('ac_predict', [
        ('Q80 anchor', f'Q{q} anchor'),
        ("wire [7:0] capped = enhanced > 127 ? 8'd127 : enhanced;",
         f"""wire [7:0] fine = enhanced > 127 ? 8'd127 : enhanced;
    // Round the existing Q80 transform once more for key storage and coding.
    // Inter differences below use the original fine transform domain.
    wire [7:0] capped = key ? ((fine + 8'd{1 << (shift-1)}) >> {shift}) : fine;"""),
        ('$signed({ref_value[7],ref_value});',
         f"($signed({{ref_value[7],ref_value}}) <<< {shift});"),
        ('MOTION && !key ? absolute >> 2 : absolute;',
         f'key ? absolute >> {shift} : absolute >> 2;'),
        ('    wire write_extra =', uv+'    wire write_extra ='),
        ('anchor[ordinal] <= {tags,source};',
         'anchor[ordinal] <= {tags,reconstructed_uv,source[7:0]};'),
        ('{source[23:8],bottom_sum}', '{reconstructed_uv,bottom_sum}'),
        ('{source[23:8],right_sum}', '{reconstructed_uv,right_sum}'),
    ])
    for file, rtl in updates.items():
        file.write_text(rtl)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl', type=Path)
    parser.add_argument('q', type=int, choices=SHIFTS)
    args = parser.parse_args()
    stage(args.rtl, args.q)
