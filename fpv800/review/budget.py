#!/usr/bin/env python3
"""Render the delivery deadline chart from the complete 30 Hz profiles."""
import argparse
from html import escape
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path.home()/".codex/skills/fpga-diagrams/scripts"))
from art import Art,render

REPORTS=Path(__file__).resolve().parents[1]/"reports"
HEIGHTS=(360,480,540,720,1080)
BG="#091523"
PANEL="#102337"
ALT="#0d1e30"
GRID="#344b61"
TEXT="#eef7fc"
MUTED="#afc5da"
MINT="#59e6c2"
BLUE="#87baff"
AMBER="#ffcf6f"


def select(path,requested):
    data=json.loads(path.read_text())
    expected={(a,h) for a in "AB" for h in HEIGHTS}
    for name in (("board","sim") if requested=="auto" else (requested,)):
        rows=[r for r in data if r["group"]==name and r["fps"]==30]
        profiles={(r["arch"],r["height"]):r for r in rows}
        if set(profiles)!=expected:
            if requested=="auto":
                continue
            raise ValueError(f"Missing {name} profiles {expected-set(profiles)}")
        if len(rows)!=len(expected):
            raise ValueError(f"Duplicate {name} profiles")
        for r in rows:
            n=r["frames"]
            if n!=480 or r["coded"]!=n or not r["camera_excluded"]:
                raise ValueError("Chart expects 16 matched one-second clips per profile, camera excluded")
            if r["d50_fresh"]+r["d50_late"]!=n or not (0<=r["d50_unused"]<=r["d50_late"]<=n):
                raise ValueError("Unexpected presentation counts")
            if not 0<=r["p95_ms"]<=r["delay_p95"] or not math.isfinite(r["delay_p95"]):
                raise ValueError("Invalid latency")
        return name,profiles
    raise ValueError("No complete 30 Hz comparison")


def dot(art,x,y,color,r=7):
    art.add(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{color}"/>')


def diamond(art,x,y,color):
    art.path(f"M{x} {y-10} l10 10 -10 10 -10 -10 Z",fill=color)


def draw(group,profiles,dest):
    art=Art()
    w,h=1920,1150
    board=group=="board"
    max_value=max(r["delay_p95"] for r in profiles.values())
    scale=60 if max_value<=60 else 80 if max_value<=80 else 100
    left,right=310,1000
    x=lambda ms:left+min(ms,scale)/scale*(right-left)
    title="Frame delivery at the 50 ms deadline"
    source="FPGA replay    /    Measured packet-ready times" if board else "RTL simulation    /    83.33 MHz core only, PCIe and host excluded"
    art.rect(0,0,w,h,BG)
    art.mono(56,56,"TRANSCODIUM   /   CERTUSPRO-NX     •     AV1     /     800 kb/s     •     30 fps",23,MINT)
    art.txt(56,119,title,49,TEXT)
    art.txt(56,167,source,24,TEXT,bold=False,fit=930)
    art.txt(1864,167,"16 clips   ·   480 source frames per profile   ·   Camera excluded",24,MUTED,"end",False,fit=855)
    art.line(56,195,1864,195,GRID)
    art.txt(78,249,"Size",23,MUTED)
    art.txt(233,249,"Path",23,MUTED,"middle")
    for ms in range(0,scale+1,10):
        c=AMBER if ms==50 else MUTED
        art.mono(x(ms),249,f"{ms}",21,c,"middle")
    art.txt(1030,249,"ms",19,MUTED)
    dot(art,1100,226,BLUE)
    art.txt(1117,234,"Ready",21,BLUE)
    art.txt(1192,264,"p95 ms",19,MUTED,"end",False)
    diamond(art,1235,226,MINT)
    art.txt(1253,234,"At link end",21,MINT)
    art.txt(1380,264,"p95 ms",19,MUTED,"end",False)
    art.txt(1543,235,"Fresh",23,MUTED,"middle")
    art.txt(1543,264,"within 50 ms",19,MUTED,"middle",False)
    art.txt(1723,235,"Late",23,MUTED,"middle")
    art.txt(1723,264,"frames",19,MUTED,"middle",False)
    art.txt(1819,235,"Unused",23,MUTED,"middle")
    art.txt(1819,264,"frames",19,MUTED,"middle",False)
    top=284
    step=132
    for k,height in enumerate(HEIGHTS):
        base=top+k*step
        art.rect(48,base,1824,step-6,PANEL if k%2==0 else ALT,13)
        art.txt(173,base+73,f"{height}p",27,TEXT,"end")
        for ms in range(0,scale+1,10):
            art.line(x(ms),base,x(ms),base+step-6,GRID if ms!=50 else AMBER,1 if ms!=50 else 2.5)
        art.line(1406,base+12,1406,base+step-18,GRID,1)
        for idx,arch in enumerate("AB"):
            r=profiles[arch,height]
            cy=base+33+60*idx
            art.rect(209,cy-20,48,40,"#1a3951",8)
            art.mono(233,cy+8,arch,23,TEXT,"middle")
            ready,total=r["p95_ms"],r["delay_p95"]
            fresh=100*r["d50_fresh"]/r["frames"]
            tooltip=f"{arch} {height}p • {ready:.3f} ms ready • {total:.3f} ms delivered • {r['d50_fresh']} fresh"
            art.add("<g><title>"+escape(tooltip)+"</title>")
            art.line(left,cy,x(ready),cy,"#446c95",6)
            art.line(x(ready),cy,x(total),cy,"#367c80",6)
            for v,color,symbol in [(ready,BLUE,dot),(total,MINT,diamond)]:
                if v>scale:
                    y=cy+(-8 if v==ready else 8) if min(ready,total)>scale else cy
                    art.path(f"M{right+6} {y-7} l15 7 -15 7 Z",fill=color)
                else:
                    symbol(art,x(v),cy,color)
            art.mono(1192,cy+9,f"{ready:.1f}",25,BLUE,"end",fit=118)
            art.mono(1380,cy+9,f"{total:,.1f}",25,MINT,"end",fit=158)
            art.rect(1433,cy-6,117,12,"#31485f",6)
            if fresh>0:
                art.rect(1433,cy-6,117*fresh/100,12,MINT,6)
            art.mono(1659,cy+9,f"{fresh:.1f}%",24,TEXT,"end")
            for px,key in ((1723,"d50_late"),(1819,"d50_unused")):
                count=r[key]
                art.mono(px,cy+9,str(count),24,AMBER if count else MUTED,"middle")
            art.end()
    art.txt(56,990,"A   On-chip only",23,TEXT)
    art.txt(320,990,"B   External reference",23,TEXT)
    art.line(673,968,673,994,AMBER,3)
    art.txt(692,990,"50 ms deadline",23,AMBER)
    extra=f"Arrows indicate values above {scale} ms." if max_value>scale else "Pooled p95 across all coded frames."
    art.txt(1864,990,extra,22,MUTED,"end",False)
    art.line(56,1016,1864,1016,GRID)
    art.txt(56,1064,"Delivery includes encoder queueing and complete packets serialized on an ideal 800 kb/s link. Decode and display time are excluded.",23,MUTED,bold=False,fit=1808)
    art.txt(56,1107,"A fresh frame meets its own 50 ms deadline. Late frames may still appear later. Unused frames never appear in the one-second replay.",23,MUTED,bold=False,fit=1808)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        root=Path(tmp)/dest.name
        render(art,root,w,h,title,source+". Modeled delivery and presentation at 50 ms.")
        for ext in (".png",".svg"):
            root.with_suffix(ext).replace(dest.with_suffix(ext))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",choices=("auto","board","sim"),default="auto")
    parser.add_argument("--profiles",type=Path,default=REPORTS/"profiles.json")
    parser.add_argument("--out",type=Path,default=REPORTS/"latency")
    a=parser.parse_args()
    group,profiles=select(a.profiles,a.source)
    draw(group,profiles,a.out)
    print(group,a.out.with_suffix(".png"),a.out.with_suffix(".svg"))
