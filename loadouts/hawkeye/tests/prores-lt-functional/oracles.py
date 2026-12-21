#!/usr/bin/env python3
"""Reproduce checked native camera oracles from an actual RTL scaler capture."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess

from board_top import HERE, QUARTUS, HELPER, check_decoders, checked, checked_planar_frames, full_camera_scaler, require


def write_packet(path, data, row):
    require(len(data) == row['bytes'] and sha256(data).hexdigest() == row['sha256'],
            f'packet size or hash differs at {path.name}')
    path.write_bytes(data)


def stage_source(work, output, receipt):
    fixture = json.loads((work / 'fixture.json').read_text())
    original = receipt['source_packets']
    require(fixture['clip_sha256'] == receipt['source_clip_sha256'], 'source clip differs')
    with (work / 'input.prores').open('rb') as stream:
        for index, row in enumerate(original):
            write_packet(output / f'frame-{index}.prores', stream.read(row['bytes']), row)
        require(not stream.read(1), 'extra ProRes packets in the fixture')

    capture = checked(work / 'p1-hd/rtl-1080p.nv12', receipt['rtl_scaled_nv12_sha256'])
    luma_bytes = 1920 * 1080
    frame_bytes = luma_bytes * 3 // 2
    require(capture.stat().st_size == len(original) * frame_bytes, 'scaler capture extent differs')
    # Re-layout the RTL surface from NV12 into I420 without changing sample values or geometry.
    planar = output / 'rtl-scaled.i420'
    with capture.open('rb') as src, planar.open('wb') as dst:
        for _ in original:
            frame = src.read(frame_bytes)
            chroma = frame[luma_bytes:]
            dst.write(frame[:luma_bytes] + chroma[::2] + chroma[1::2])
    return planar


def av1_encode(output, planar, verilator, source, driver):
    tool = HELPER['resolve_tool'](verilator)
    obj = output / 'obj'
    model = 'av1_dc_gop1080'
    command = [tool, '--cc', '--exe', '--build', '-j', '2', '--Mdir', obj, '--top-module', model,
               source('av1_tile_range_writer.sv'), source(f'{model}.sv'), driver]
    HELPER['run_logged'](command, output, output / 'av1-build.log', HELPER['verilator_environment'](tool))
    encoded, recon = output / 'reference.obu', output / 'av1-reconstructed.i420'
    HELPER['run_logged']([obj / f'V{model}', planar, encoded, recon], output, output / 'av1-encode.log')
    return encoded, recon


def hevc_planar_pictures(frames, source):
    pcm = run_path(str(HERE.parents[1] / 'transcoder/hevc/replay_pcm.py'))
    header = bytes.fromhex(source('header.hex').read_text())
    prefix = [bytes.fromhex(line) for line in source('prefixes.hex').read_text().splitlines()]
    block = pcm['CTU_BYTES']
    for frame in frames:
        require(len(frame) == pcm['FRAME_BYTES'], 'truncated I420 picture')
        samples = pcm['to_ctus'](frame)
        body = b''.join(prefix[min(index, len(prefix) - 1)] + samples[offset:offset + block]
                        for index, offset in enumerate(range(0, len(samples), block)))
        yield header + pcm['escape'](body + pcm['END'])


def hevc_access_units(planar, source):
    with planar.open('rb') as src:
        yield from hevc_planar_pictures(iter(lambda: src.read(1920 * 1080 * 3 // 2), b''), source)


def hevc_encode(output, planar, source):
    encoded = output / 'reference.hevc'
    with encoded.open('wb') as dst:
        for frame in hevc_access_units(planar, source):
            dst.write(frame)
    return encoded


def source_resolver(board):
    recipe = QUARTUS / 'prores-hevc-1080p'
    manifest_path = checked(recipe / 'manifest.json', board['oracle_generation']['common_manifest_sha256'])
    manifest = json.loads(manifest_path.read_text())

    def source(name):
        relative = f'pcm-rtl/{name}'
        return checked(recipe / relative, manifest['source_files'][relative])

    return source


def hevc_sixty(args):
    published = HERE.parents[3] / 'benchmarks/hawkeye/blackmagic-lt-1080-scaler-60-rtl.json'
    report = json.loads(published.read_text())
    fixture = json.loads((args.work / 'fixture.json').read_text())
    frames = report['consecutive_distinct_pictures']
    require(frames == len(fixture['frames']) == 60 and fixture['clip_sha256'] == report['source_sha256'],
            'expected the sixty published original camera packets')
    capture_hash = report['routes']['p4']['capture_sha256']
    source = source_resolver(json.loads((HERE / 'board.json').read_text()))
    capture = checked(args.work / 'p4-hd/rtl-1080p.nv12', capture_hash)
    luma_bytes = 1920 * 1080
    frame_bytes = luma_bytes * 3 // 2
    require(capture.stat().st_size == frames * frame_bytes == report['reference_visible_bytes'],
            'published FPGA scaler capture extent differs')
    output = args.output.resolve()
    output.mkdir()
    planar = output / 'rtl-scaled.i420'
    rows = []
    with capture.open('rb') as src, planar.open('wb') as dst, (args.work / 'input.prores').open('rb') as packets:
        for index, row in enumerate(fixture['frames']):
            frame = src.read(frame_bytes)
            require(sha256(frame).hexdigest() == row['scaled_reference_sha256'], f'FPGA scaler frame {index} differs')
            chroma = frame[luma_bytes:]
            dst.write(frame[:luma_bytes] + chroma[::2] + chroma[1::2])
            write_packet(output / f'frame-{index}.prores', packets.read(row['bytes']),
                         {'bytes': row['bytes'], 'sha256': row['packet_sha256']})
        require(not packets.read(1), 'extra original ProRes packets')
    encoded = output / 'reference.hevc'
    with encoded.open('wb') as dst:
        for index, frame in enumerate(hevc_access_units(planar, source)):
            (output / f'frame-{index}.hevc').write_bytes(frame)
            dst.write(frame)
            rows.append({'frame': index, 'bytes': len(frame), 'sha256': sha256(frame).hexdigest()})
    require(len(rows) == frames, 'wrong HEVC output picture count')
    with planar.open('rb') as stream:
        decoded = file_digest(stream, 'sha256').hexdigest()
    with encoded.open('rb') as stream:
        encoded_hash = file_digest(stream, 'sha256').hexdigest()
    check_decoders(encoded, 'hevc', dict.fromkeys(('ffmpeg', 'libde265'), decoded), args.ffmpeg, args.dec265)
    result = {'scope': 'sixty original Blackmagic packets and deterministic lossless HEVC comparison from the FPGA RTL scaler',
              'physical_hardware': False, 'frames': frames, 'capture_sha256': capture_hash,
              'hevc': {'frames': rows, 'elementary_sha256': encoded_hash, 'decoded_i420_sha256': decoded}}
    report_path = output / 'result.json'
    report_path.write_text(json.dumps(result, indent=2) + '\n')
    print(report_path)


def hevc_full_clip(args):
    report = full_camera_scaler()
    frames = report['frames']
    fixture = json.loads(checked(args.work / 'fixture.json', report['original_fixture_sha256']).read_text())
    require(frames == len(fixture['frames']) == 135 and fixture['clip_sha256'] == report['source_clip_sha256'],
            'expected the full original 135-picture Blackmagic fixture')
    capture = checked(args.work / 'p4-hd/rtl-1080p.nv12', report['rtl_1080p_nv12_sha256'])
    source = source_resolver(json.loads((HERE / 'board.json').read_text()))
    output = args.output.resolve()
    output.mkdir()
    packets = []
    packet_hash = sha256()
    with (args.work / 'input.prores').open('rb') as stream:
        for index, (row, timing) in enumerate(zip(fixture['frames'], report['source_timestamps'], strict=True)):
            pts, dts, duration = timing
            require(row['frame'] == index and row['offset'] == stream.tell(),
                    f'wrong original ProRes packet index at picture {index}')
            data = stream.read(row['bytes'])
            packet_hash.update(data)
            write_packet(output / f'frame-{index}.prores', data,
                         {'bytes': row['bytes'], 'sha256': row['packet_sha256']})
            packets.append({'frame': index, 'input_bytes': row['bytes'], 'input_sha256': row['packet_sha256'],
                            'pts': pts, 'dts': dts, 'duration': duration, 'random_access': True})
        require(not stream.read(1), 'extra original ProRes packets')
    require(len(packets) == frames and packet_hash.hexdigest() == report['source_camera_packet_sha256'],
            'wrong full-clip ProRes picture count or stream hash')
    (output / 'input-manifest.json').write_text(json.dumps({
        'input_source': 'vid-prores-lt-blackmagic.mov', 'codec': 'prores',
        'source_sha256': report['source_clip_sha256'], 'geometry': report['input_dimensions'],
        'time_base': report['source_time_base'], 'frame_rate': report['source_fps'], 'frames': packets,
    }, indent=2) + '\n')
    decoded_hash, stream_hash = sha256(), sha256()

    def pictures():
        for planar in checked_planar_frames(capture, frames, fixture['frames']):
            decoded_hash.update(planar)
            yield planar

    rows = []
    for index, frame in enumerate(hevc_planar_pictures(pictures(), source)):
        (output / f'frame-{index}.hevc').write_bytes(frame)
        stream_hash.update(frame)
        rows.append({'frame': index, 'bytes': len(frame), 'sha256': sha256(frame).hexdigest()})
    require(len(rows) == frames, 'wrong full-clip HEVC picture count')
    result = {'scope': 'full original Blackmagic clip with deterministic PCM HEVC comparison from FPGA scaler RTL',
              'physical_hardware': False, 'frames': frames, 'capture_sha256': report['rtl_1080p_nv12_sha256'],
              'source_clip_sha256': report['source_clip_sha256'],
              'hevc': {'frames': rows, 'elementary_sha256': stream_hash.hexdigest(),
                       'decoded_i420_sha256': decoded_hash.hexdigest()}}
    report_path = output / 'result.json'
    report_path.write_text(json.dumps(result, indent=2) + '\n')
    print(report_path)


def generate(args):
    receipt = json.loads((HERE / 'board.json').read_text())
    inputs = receipt['oracle_generation']
    source = source_resolver(receipt)
    driver = checked(HERE / 'av1_dc_gop1080_tb.cpp', inputs['av1_reference_testbench_sha256'])

    output = args.output.resolve()
    output.mkdir()
    planar = stage_source(args.work, output, receipt)
    av1, av1_recon = av1_encode(output, planar, args.verilator, source, driver)
    hevc = hevc_encode(output, planar, source)
    result = {'frames': len(receipt['source_packets']), 'capture_sha256': receipt['rtl_scaled_nv12_sha256']}
    for route, ext, codec, elementary, recon in (('p1', 'obu', 'av1', av1, av1_recon),
                                                 ('p4', 'hevc', 'hevc', hevc, planar)):
        entry = receipt['routes'][route]
        expected = entry['encoded_oracles']
        checked(elementary, expected['elementary_sha256'])
        decoded = expected['decoded_i420_sha256']
        checked(recon, decoded)
        check_decoders(elementary, ext, dict.fromkeys(entry['proof']['stock_decoder_i420_sha256'], decoded),
                       args.ffmpeg, args.dec265)
        with elementary.open('rb') as stream:
            for index, row in enumerate(expected['frames']):
                write_packet(output / f'frame-{index}.{ext}', stream.read(row['bytes']), row)
        result[codec] = expected
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(output / 'result.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path, help='Work directory from run.py with a completed scaler replay')
    parser.add_argument('output', type=Path)
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--ffmpeg', default='ffmpeg')
    parser.add_argument('--dec265', default='dec265')
    sizes = parser.add_mutually_exclusive_group()
    sizes.add_argument('--hevc-sixty', action='store_true', help='prepare the sixty-picture P4 HEVC comparison')
    sizes.add_argument('--hevc-full-clip', action='store_true', help='prepare the full 135-picture P4 HEVC comparison')
    try:
        args = parser.parse_args()
        if args.hevc_sixty:
            hevc_sixty(args)
        elif args.hevc_full_clip:
            hevc_full_clip(args)
        else:
            generate(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
