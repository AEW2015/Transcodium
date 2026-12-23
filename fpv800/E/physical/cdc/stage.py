#!/usr/bin/env python3
"""Append pin-level LPDDR4 reset and B-channel CDC limits to a private release/rtl copy.

Run python3 -B E/physical/cdc/stage.py K/build/release/rtl [--dry-run].
Requires the full corrected I/O PDC, shared codec clock and split local
statistics bank resets. It never modifies HDL, generated IP or map outputs.
"""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import subprocess

HERE=Path(__file__).resolve().parent
BASE='ba5b4a404a5b0abb29bf6897c939931fb0d776fa9848429af85b3036603ccb32'
RTL={
    'board_top.sv':'31b061b622ac73bba8571792301a00529fcfcd9dd94beacf53a49f08428cbd52',
    'bridge_top.sv':'0a175d58e0d732a5612d83882236402f80e3cda96a74291d98d31cc897722bef',
    'dma_bench_wide.sv':'a7a796b8494de654419a0200b38308f6115cb620befec3e9bd11ca7864a9528d',
    'lpddr4_mc.sv':'d5eb641065b80e1d867586f042a48804bb9d089a14c7205e9fba8b4a11f6a630'
}
FIFO='u_lpddr4_mc/lscc_lpddr4_mc_inst/AXI_BI.u_axi_if/u_wr/ASYNC.u_resp_fifo/u_fifo_dc/'
RESET=[(source,f'{bank}_reg[{bit}].ff_inst/LSR')
       for source,bank,size in (('application/cfg_response.reset_q.ff_inst/Q','sclk_rst_pipe',4),
                                ('sclk_rst_pipe_reg[3].ff_inst/Q','seq_release',8))
       for bit in range(size)]
BOUND=(FIFO+'*.*_inst/WDO*', FIFO+'genblk17.async.out_buffer*.ff_inst/DF')
ADDED=[['set_false_path','-from',src,'-to',dst] for src,dst in RESET]+[
       ['set_max_delay','-from',BOUND[0],'-to',BOUND[1],'-datapath_only','5']]
APPEND=('''
# The independent 125 and 100 MHz oscillators have no common phase.
# Async assertion only. Leave all reset release shift data paths timed.
'''+''.join(f'set_false_path -from [get_pins {{{src}}}] -to [get_pins {{{dst}}}]\n'
             for src,dst in RESET)+'''
# Fifth async AXI FIFO, one DPR16X4 holding B IDs. Follow the generated
# 5 ns WDO bound on the other four FIFOs, limited to the ID output bank.
'''+f'set_max_delay -from [get_pins {{{BOUND[0]}}}] -to [get_pins {{{BOUND[1]}}}] -datapath_only 5\n').encode()


def require(ok,reason):
    if not ok: raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def validate(folder,patched=True):
    for name,expected in RTL.items():
        require(digest((folder/name).read_bytes())==expected,'Unreviewed HDL '+name)
    pdc=folder/'bridge.pdc'
    data=pdc.read_bytes()
    if patched:
        require(data.endswith(APPEND),'CDC suffix missing or changed')
        require(digest(data[:-len(APPEND)])==BASE,'Prior PDC differs')
    else:
        require(digest(data)==BASE,'Expected full-I/O PDC with no CDC additions')
    # Parse the entire Tcl file without relying on Radiant simulation.
    tcl=(HERE.parent/'extract.tcl').read_text().split('foreach path $argv')[0]
    payload=data if patched else data+APPEND
    result=subprocess.run(['tclsh'],input=(tcl+'\nif {[catch {\n'+payload.decode()+
        '\n} msg]} {puts stderr $msg; exit 1}\n'),text=True,check=True,capture_output=True)
    ops=[line.split('\t') for line in result.stdout.splitlines()]
    require(ops[-len(ADDED):]==ADDED,'CDC argument mismatch')
    require(all(ops.count(added)==1 for added in ADDED),'Duplicate CDC command')
    return dict(base=BASE,updated=digest(payload),exceptions=len(RESET),bounded=BOUND,limit_ns=5)


def stage(folder,dry_run=False):
    pdc=folder/'bridge.pdc'
    require(not pdc.is_symlink() and pdc.stat().st_nlink==1,'PDC must be private')
    require(not (folder.parent/'inputs.sha256').exists(),'Cannot modify archived map inputs')
    evidence=validate(folder,patched=False)
    if not dry_run:
        with pdc.open('ab') as target:
            target.write(APPEND)
        validate(folder)
    return dict(path=str(pdc),dry_run=dry_run,**evidence)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl',type=Path)
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    print(json.dumps(stage(args.rtl,args.dry_run),indent=2))
