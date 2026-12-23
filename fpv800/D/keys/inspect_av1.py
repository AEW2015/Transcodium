"""D AV1 syntax and independent uncropped decoder checks. Offline only."""
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from D.verify.check_last import CODECS, FF, LIB, Repack, check128, filehash, require

WIDTH,HEIGHT=854,480
CW,CH=896,512
STRIDE=CW*CH*3//2
RATE=30
SURFACE=WIDTH*HEIGHT*3//2
CHECK_BYTES=CW*CH//256*272


def units(packet,key):
    """The adapter uses low-overhead, length-delimited OBUs without extensions."""
    cursor=0
    obs=[]
    while cursor<len(packet):
        header=packet[cursor]
        cursor+=1
        require(header&0x87==2,"unsupported OBU header")
        length=0
        for i in range(8):
            require(cursor<len(packet),"missing OBU length")
            byte=packet[cursor]
            cursor+=1
            length|=(byte&127)<<(7*i)
            if not byte&128:
                break
        else:
            raise ValueError("unterminated OBU length")
        require(length<=len(packet)-cursor,"truncated OBU")
        obs.append((header>>3,length))
        cursor+=length
    kinds=[k for k,_ in obs]
    require(kinds==([2,1,6] if key else [2,6]),f"unexpected OBU sequence {kinds}")
    require(obs[0][1]==0 and obs[-1][1]>0,"delimiter or frame size")
    if key:
        require(obs[1][1]>0,"missing sequence header")
    return kinds


def run_ffmpeg(ff,arguments,data):
    cmd=[str(ff),"-nostdin","-hide_banner","-xerror","-threads","1","-filter_threads","1",*arguments]
    result=subprocess.run(cmd,input=data,capture_output=True,timeout=90)
    if result.returncode:
        raise ValueError(f"{Path(ff).name} failed ({result.returncode}) {result.stderr[-1024:].decode(errors='replace')}")
    return result


def header_trace(ff,payload):
    cmd=['-v','info','-f','obu','-i','pipe:0','-map','0:v:0','-c:v','copy',
         '-bsf:v','trace_headers','-f','null','-']
    proc=run_ffmpeg(ff,cmd,payload)
    lines=proc.stderr.decode(errors='replace').splitlines()
    packets=[]
    for raw in lines:
        line=re.search(r'\[trace_headers\s+@[^]]+\]\s*(.*)',raw)
        if not line:
            continue
        text=line[1]
        start=re.match(r'Packet:\s*(\d+) bytes',text)
        if start:
            packets.append(dict(length=int(start[1]),fields={}))
        if packets:
            match=re.match(r'\d+\s+(\w+(?:\[\d+\])?)\s+.*?=\s*(-?\d+)\s*$',text)
            if match:
                packets[-1]['fields'].setdefault(match[1],[]).append(int(match[2]))
    require(packets,"FFmpeg emitted no trace_headers packet records")
    return packets


def check_trace(parsed,packets,keys):
    require(len(parsed)==len(packets),f"trace reported {len(parsed)} packets, expected {len(packets)}")
    records=[]
    offset=0
    for i,(row,packet) in enumerate(zip(parsed,packets,strict=True)):
        key=i in keys
        kinds=units(packet,key)
        fields=row['fields']
        require(row["length"]==len(packet),f"frame {i} header byte count")
        def field(name,expected):
            require(fields.get(name)==[expected],
                    f"frame {i} {name} expected {expected}, got {fields.get(name)}")
        require(fields.get("obu_type")==kinds,f"frame {i} traced OBU types {fields.get('obu_type')}")
        field("frame_type",0 if key else 1)
        field("show_frame",1)
        field("show_existing_frame",0)
        field("base_q_idx",160)
        field("frame_size_override_flag",0)
        field("render_and_frame_size_different",1)
        field("render_width_minus_1",WIDTH-1)
        field("render_height_minus_1",HEIGHT-1)
        if key:
            field("seq_profile",0)
            field("max_frame_width_minus_1",CW-1)
            field("max_frame_height_minus_1",CH-1)
            if "refresh_frame_flags" in fields:
                field("refresh_frame_flags",255)
        else:
            field("refresh_frame_flags",1)
            for ref in range(7):
                field(f"ref_frame_idx[{ref}]",0)
        records.append(dict(frame=i,offset=offset,bytes=len(packet),key=int(key),
                            frame_type=fields['frame_type'][0],show_frame=fields['show_frame'][0],
                            sequence_header=int(1 in kinds),base_q_idx=fields['base_q_idx'][0],
                            refresh_flags='all (implicit)' if key and 'refresh_frame_flags' not in fields
                                          else fields['refresh_frame_flags'][0],
                            ref_idx0=None if key else fields['ref_frame_idx[0]'][0],
                            render_width=WIDTH,render_height=HEIGHT))
        offset+=len(packet)
    return records


def decode(ff,codec,payload,n):
    cmd=['-v','error','-c:v',codec,'-f','obu','-i','pipe:0','-map','0:v:0',
         '-fps_mode','passthrough','-pix_fmt','yuv420p','-threads','1','-f','rawvideo','pipe:1']
    result=run_ffmpeg(ff,cmd,payload)
    require(not result.stderr,f"{codec} unexpected diagnostic {result.stderr[:240]!r}")
    require(len(result.stdout)==STRIDE*n,f"{codec} expected {n} coded pictures, got {len(result.stdout)} bytes")
    return result.stdout


def last_words(raw,checks,codec):
    packer=Repack(WIDTH,HEIGHT)
    data=memoryview(raw)
    for i,expected in enumerate(checks):
        packer.raw[:]=data[i*STRIDE:(i+1)*STRIDE]
        packer.digest()  # Fill all records and check chroma constancy.
        actual=check128(packer.records)
        require(expected==actual,f"{codec} frame {i} LAST expected {expected}, got {actual}")


def intact_decode(ff,payload,checks):
    reference=None
    for codec in CODECS:
        raw=decode(ff,codec,payload,len(checks))
        last_words(raw,checks,codec)
        if reference is None:
            reference=raw
        else:
            require(raw==reference,"uncropped decoders differ")
    return reference


def seek_checks(ff,packets,keys,reference):
    """New decoder per suffix, with no preceding frames, context or extradata."""
    results=[]
    for i in keys[1:]:
        suffix=b''.join(packets[i:])
        expected=reference[i*STRIDE:]
        for codec in CODECS:
            candidate=decode(ff,codec,suffix,len(packets)-i)
            require(candidate==expected,f"{codec} fresh start at key {i} disagrees with intact suffix")
            del candidate
        results.append(dict(start=i,pictures=len(packets)-i,obu_sha256=sha256(suffix).hexdigest(),
                            decoded_sha256=sha256(expected).hexdigest()))
    return results
