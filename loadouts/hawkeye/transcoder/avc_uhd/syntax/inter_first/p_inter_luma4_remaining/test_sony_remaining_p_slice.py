#!/usr/bin/env python3
"""Verify an original later Sony AU3 P VCL with mixed 8x8 and 4x4 residuals."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import shutil
import sys

HERE = Path(__file__).resolve().parent
THIRD = HERE.parent / "p_inter_luma4_slice"
sys.path.insert(0, str(THIRD))
import test_sony_third_p_slice as third
from probe_p_remaining_slices import probe
from stage_remaining_p_slice import stage_driver

TX4, RASTER, BASE, RESTART = third.TX4, third.RASTER, third.BASE, third.RESTART
SOURCE_ADDRESS = re.compile(
    rb"HAWKEYE_NEXT_\w+ 3 (\d+)|HAWKEYE_P_(?:ROW_TYPE|ROW_SUBPART|RASTER_SKIP|PICTURE_TRANSFORM) (\d+)|HAWKEYE_P_I8_(\d+) "
)


def extend_sources(work, sources):
    sources = third.extend_sources(work, sources)
    stage_driver(work)
    return sources


def source_log(oracle, work, first, last):
    scope = work/"p-vcl-source.log"
    with (oracle/"p-raster-probe.log").open("rb") as reader, scope.open("xb") as writer:
        for line in reader:
            found = SOURCE_ADDRESS.search(line)
            if found:
                address = int(next(value for value in found.groups() if value is not None))
                if first <= address <= last:
                    writer.write(line)
    return scope


def scaling_lists(headers, pps):
    entries = BASE.expected_from_trace(headers)[pps][2]
    weights = {}
    for category,count in ((1,16),(2,16),(3,16),(6,64)):
        raster = sorted((position,value) for index,_,position,value in entries if index == category)
        BASE.require([p for p,_ in raster] == list(range(count)), f"missing source scaling list {category}")
        weights[category] = bytes(value for _,value in raster)
    return weights


def padded_causal_edges(stock, rows, address, first):
    edges = bytearray(third.tx4.restart.HANDOFF.current_edges(stock,rows,address))
    above, west = address >= first+240, address%240 != 0
    if not above:
        for begin,end in ((0,16),(32,48),(56,64)):
            edges[begin:end] = bytes(end-begin)
    if not west:
        for begin,end in ((16,32),(48,56),(64,72)):
            edges[begin:end] = bytes(end-begin)
    if address%240 == 239:
        edges[32:40] = bytes(8)
    if not (above and west):
        edges[72:75] = bytes(3)
    return bytes(edges), {"above":above,"west":west,"above_right":above and address%240 != 239,
                         "above_left":above and west}


def intra_vector(work, parsed, text, stock, rows, address, first, weights):
    stages, levels, *_ = parsed
    bounds = {phase:stages[3,address,phase] for phase in ("skip","type","cbp","qp","residual","terminate")}
    transform,*luma,chroma = [tuple(map(int,fields.split())) for fields in
                              re.findall(rf"HAWKEYE_P_I8_{address} \w+ ([^\n]+)",text)]
    BASE.require(len(luma)==4 and len(transform)==8 and bounds["cbp"][3] in (15,31), "unexpected native intra case")
    modes = [entry[-1] for entry in luma]
    word = sum(modes[2*(y//2) + x//2] << (4*(y*4 + x)) for y in range(4) for x in range(4))
    cbp = bounds["cbp"][3]
    pixels = RASTER.stock_macroblock(stock,address)
    tiled = b"".join(pixels[16*row+x:16*row+x+8] for y in (0,8) for x in (0,8) for row in range(y,y+8))
    pixels = tiled + pixels[256:]
    edges, available = padded_causal_edges(stock,rows,address,first)
    reference = levels[3,address]
    path = work/f"private-intra-{address}.txt"
    with path.open("x") as stream:
        print(address,cbp&15,cbp>>4,chroma[-2],*bounds["qp"][3:],f"{word:x}",file=stream)
        print(*bounds["skip"],file=stream)
        for state in (stages[3,address-1,"terminate"],bounds["type"],transform,chroma,bounds["qp"],bounds["residual"],bounds["terminate"]):
            print(*state[:3],file=stream)
        for block in BASE.block_references(reference,3,cbp):
            print(*block,file=stream)
        print(edges.hex(),weights[6].hex(),pixels.hex(),weights[1].hex(),weights[2].hex(),file=stream)
    return path, {"address":address,"xy":[address%240,address//240],"cbp":cbp,"luma_modes":modes,
                  "chroma_mode":chroma[-2],"edges_available":available,"stock_cabac_checkpoints":bounds,
                  "stock_transform_bits_range_offset":transform[:3],"stock_post_modes_bits_range_offset":chroma[:3],
                  "reconstructed_pixels_sha256":sha256(pixels).hexdigest()}


def write_vectors(work,args,manifest,source,cases,first_row,weights):
    first,last = source["first_mb"],source["last_mb"]
    excluded = tuple(item["address"] for item in source["intra_macroblocks"])
    rbsp = BASE.row.original_nal(args.fixture,manifest,{"au":3,"first_mb":first})
    native = rbsp[source["cabac_rbsp_byte_offset"]:]
    BASE.require(sha256(native).hexdigest()==source["cabac_payload_sha256"],"source VCL payload changed")
    original,cabac = RASTER.vectors(work,args.fixture,manifest,args.headers,cases,first_row,last+1,
                                   separate_addresses=excluded,start=first,slice_payload=native)
    BASE.require(cabac==native and cases[last]["boundaries"]["terminate"][3]==1,"complete native VCL end differs")
    target = work/"private-native-vcl-vectors.txt"
    edge_checks = {"left_tx4_reads":0,"above_tx4_reads":0,"left_tx4_to_tx4":0,"above_tx4_to_tx4":0}
    with original.open() as reader,target.open("x") as writer:
        for address in range(first,last+1):
            if address in excluded:
                continue
            case = cases[address]
            left = cases[address-1] if address%240 else None
            above = cases[address-240] if address>=first+240 else None
            for label,neighbor in (("left",left),("above",above)):
                if neighbor and third.has_luma4(neighbor):
                    edge_checks[f"{label}_tx4_reads"] += 1
                    if third.has_luma4(case):
                        edge_checks[f"{label}_tx4_to_tx4"] += 1
            for _ in range(7+len(case["updates"])):
                writer.write(next(reader))
            fields = next(reader).split()
            BASE.require(len(fields)==5 and list(map(len,fields[1:]))==[128,32,32,768],"native vector payload differs")
            fields.insert(2,weights[3].hex())
            writer.write(" ".join(fields)+"\n")
            for _ in case["blocks"]:
                writer.write(next(reader))
            writer.write(next(reader).rstrip("\n")+f" {int(address==first)} {int(address==last)} "
                         f"{third.edge_flags(left,'right')} {third.edge_flags(above,'bottom')}\n")
        BASE.require(not reader.read(1),"trailing native vectors")
    original.unlink()
    return target,native,edge_checks


def extend_sources(work,sources):
    sources = third.extend_sources(work,sources)
    stage_driver(work)
    return sources


def measure(work,executable,args,vectors,source,cases,intra_paths,native):
    first,last = source["first_mb"],source["last_mb"]
    initial = (first,0,first//240,0,0,9,510,source["initial_cabac_offset"])
    terminal = (*cases[last]["boundaries"]["terminate"][:4],len(native),len(intra_paths)*64)
    observations=[]
    for gap in (0,3):
        output = work/f"gaps-{gap}.log"
        with output.open("w") as stream:
            subprocess.run([executable,args.reference,vectors,str(gap),*intra_paths],stdout=stream,check=True,timeout=720)
        observed_start,observed_end = None,None
        seen = first
        intra,readbacks = {},{}
        total = Counter()
        for line in output.read_text().splitlines():
            tag,*fields = line.split()
            if tag in ("NATIVE_RESTART","NATIVE_TERMINATE"):
                checkpoint=tuple(map(int,fields))
                if tag=="NATIVE_RESTART":
                    observed_start=checkpoint
                else:
                    observed_end=checkpoint
                continue
            if tag == "INTRA_EDGES":
                address,samples=map(int,fields)
                readbacks[address]=samples
                continue
            if tag == "INTRA":
                address,pixels,blocks,causal,stalls,cycles=map(int,fields)
                BASE.require((pixels,blocks,causal)==(384,14,75),"intra output differs")
                intra[address]={"model_cycles":cycles,"pixel_stall_cycles":stalls}
            else:
                address,pixels,updates,reads,clamps,tail,_,_,_,_,cycles=map(int,fields)
                BASE.require(int(tag)==3 and pixels==384 and updates==len(cases[address]["updates"]),
                             "native inter output differs")
                total.update(reference_reads=reads,clamped_reference_reads=clamps,mvd_context_commits=updates,
                             header_residual_context_commits=tail,inter_model_cycles=cycles)
            BASE.require(address==seen,"native macroblock order changed")
            seen+=1
        BASE.require(seen==last+1 and observed_start==initial and observed_end==terminal and
                     len(intra)==len(intra_paths) and readbacks=={a:64 for a in intra},"native VCL coverage or arithmetic differs")
        observations.append({"configured_gap_cycles":gap,"native_macroblocks_verified":seen-first,
                             "reconstructed_yuv_samples_matched":384*(seen-first),"reference_and_cycle_metrics":dict(total),
                             "native_cabac_start":observed_start,"positive_terminate":observed_end,
                             "intra_reconstruction":intra,"committed_intra_edge_readbacks":readbacks})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work","fixture","headers","prefix","reference"):
        parser.add_argument(name,type=lambda value:Path(value).resolve())
    parser.add_argument("--slice-index",type=int,choices=range(3,8),required=True)
    choices=parser.add_mutually_exclusive_group(required=True)
    choices.add_argument("--oracle-work",type=lambda value:Path(value).resolve())
    choices.add_argument("--ffmpeg-archive",type=lambda value:Path(value).resolve())
    parser.add_argument("--ffmpeg",default="ffmpeg")
    parser.add_argument("--verilator",default="verilator")
    args = parser.parse_args()
    work=args.work
    work.mkdir(mode=0o700,parents=True)
    inventory_path=RESTART/"sony-p-picture-vcl-inventory.json"
    inventory=json.loads(inventory_path.read_text())
    source=inventory["slices"][args.slice_index]
    first_row=json.loads(RASTER.FIRST_ROW.read_text())
    origin=json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path=args.fixture/"packet_manifest.json"
    manifest=json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path)==origin["packet_manifest_sha256"] and BASE.digest(args.reference)==
                 origin["native_reference_i420_sha256"] and BASE.digest(args.prefix)==origin["stock_oracle"]["native_prefix_sha256"],
                 "expected verified original inputs")
    if args.oracle_work is None:
        args.oracle_work=work/"oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work,args.ffmpeg_archive,args.prefix)
    oracle=json.loads((args.oracle_work/"oracle-source.json").read_text())
    for key in ("ffmpeg_archive_sha256","native_prefix_sha256"):
        BASE.require(oracle[key]==inventory["stock_oracle"][key],f"native oracle changed {key}")
    first,last = source["first_mb"],source["last_mb"]
    cases=[None]*first
    rows=(last+1)//240
    stock=RASTER.stock_rows(args.ffmpeg,args.prefix,manifest,rows)
    log=source_log(args.oracle_work,work,first,last)
    parsed,text=RASTER.parse_source(log),log.read_text()
    weights=scaling_lists(args.headers,source["pps_id"])
    luma4={entry["address"] for entry in source["outside_current_geometry"]}
    intra={entry["address"] for entry in source["intra_macroblocks"]}
    expectations,paths=[],[]
    cursor=first
    for address in sorted(luma4|intra):
        cases.extend(RASTER.source_cases(log,stock,address,start=cursor,parsed=parsed))
        if address in intra:
            path,evidence=intra_vector(work,parsed,text,stock,rows,address,first,weights)
            paths.append(path)
            expectations.append(evidence)
            cases.append({"name":"I_8x8","cbp":evidence["cbp"],"transform":1})
        else:
            cases.append(third.luma4_case(parsed,stock,address,address==last))
        cursor=address+1
    cases.extend(RASTER.source_cases(log,stock,last+1,start=cursor,terminating_address=last,parsed=parsed))
    del parsed,text,stock
    vectors,native,checks=write_vectors(work,args,manifest,source,cases,first_row,weights)
    verilator=Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable,compiled=RASTER.build(work,verilator,first_row["compiled_sources_sha256"],last+1,extend_sources=extend_sources)
    observations=measure(work,executable,args,vectors,source,cases,paths,native)
    receipt={"schema":"hawkeye-sony-native-later-p-slice-v1","result":"PASS","verified_access_unit":3,
             "source_inventory_sha256":BASE.digest(inventory_path),"native_vcl":source,"stock_oracle":oracle,
             "source_intra_cases":expectations,"effective_4x4_edge_checks":checks,
             "observations":observations,"compiled_sources_sha256":compiled,
             "integration_sources_sha256":{name:BASE.digest(HERE/name) for name in
                                            ("test_sony_remaining_p_slice.py","probe_p_remaining_slices.py","stage_remaining_p_slice.py")}}
    output=work/f"sony-p-vcl-{args.slice_index}-complete.json"
    output.write_text(json.dumps(receipt,indent=2)+"\n")
    print(output)


if __name__ == "__main__":
    main()
