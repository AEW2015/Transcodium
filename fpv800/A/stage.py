"""Derive a native-size encoder from the 6086809 sources without editing upstream files."""
from pathlib import Path
from shutil import copytree, copyfile
import argparse

here = Path(__file__).resolve().parent
base = here.parents[1]
dest = here / 'build/staged'
rtl = dest / 'rtl'

def sub(file, pairs):
    p = rtl / (file+'.sv')
    s=p.read_text()
    for a,b in pairs:
        assert a in s, (p,a)
        s=s.replace(a,b)
    p.write_text(s)

def stage():
    for tree in ('rtl','fpga'):
        copytree(base/tree,dest/tree,dirs_exist_ok=True)
    copyfile(here/'core.sv', rtl/'core.sv')
    sub('strip_store', [('input logic clk, reset,','input logic clk, reset, input logic [12:0] blocks,'),('filled == 8160','filled == blocks')])
    sub('su65_av1_stream', [('input logic coarse,','input logic coarse, input logic [4:0] sb_end_x,sb_end_y, input logic [15:0] rate_step,'),
        ("5'(WIDTH/64-1)",'sb_end_x'),("5'(HEIGHT/64-1)",'sb_end_y'),('controller (','controller (.rate_step,')])
    # Q10 target accumulation for arbitrary dimensions. 16 byte pressure step.
    sub('av1_rate_control', [('input logic clk, reset,','input logic clk, reset, input logic [15:0] rate_step,'),
        ('1/32 bytes','1/1024 bytes'),('PROFILE == 3 ? 12 : 11','14'),
        ('[25:0]','[30:0]'),('26\'sd14',"31'sd14"),('[24:0]','[29:0]'),
        ('target+STEP',"target+30'(rate_step)"),("actual,5'b0","actual,10'b0"),('excess[25]','excess[30]')])

if __name__=='__main__':
    stage()
