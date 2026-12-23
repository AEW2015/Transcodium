#!/usr/bin/env python3
"""Offline G/H/K LPDDR4 checks, emitting JSON and returning nonzero on any issue.

Use --map MAP for the mapping gate, add ROUTE and --before-drc through STA,
or ROUTE alone with --map MAP through DRC and bitgen. No device access.
"""
from pathlib import Path
import argparse
from collections import Counter
import json
import re
import subprocess
import sys
from audit import inspect
from cdc import check,phy
from stage import HERE,ROOT,require,IP,TEST
sys.path.insert(0,str(ROOT))
from review.audit import DB,device,single,sha,normalized,physical_terms,CORNERS,STAGES,sections,endpoint_info


# The two tested physical source trees differ only below this boundary.
# Keep board reset paths, PHY port ownership and timing exceptions reviewable.
REVIEWED={
    'board_top.sv':'31b061b622ac73bba8571792301a00529fcfcd9dd94beacf53a49f08428cbd52',
    'bridge_top.sv':'0a175d58e0d732a5612d83882236402f80e3cda96a74291d98d31cc897722bef',
    'bridge.pdc':'ec198804a111774e30df1e15bceb9ae0817b89efcb05173ad7930831afade186',
    'clocks.ldc':'2538230de959bf11b98997f3bb726a3588d97a01861510f5d76eca5ee4a33b01',
    'pll_250.sv':'12fb88da66ff6ad51ec2d7a75a4f1ed5f59e4efe1799d460e162fb282d26b04c',
    'lpddr4_apb_init_debug.sv':'8e0634cfc8a26fc21a9f325656a09ef9b67e40c81e0a220e90bf09e8d9204605',
}


FULL_IO='ba5b4a404a5b0abb29bf6897c939931fb0d776fa9848429af85b3036603ccb32'

def only_unused_clkop(folder,diagnostics,dropped,build):
    """Accept only the exact generated pair targeting a removed output."""
    path='u_lpddr4_mc/lscc_lpddr4_mc_inst/u_lp4mem/u_pll/gen_no_refclk_mon.u_PLL.PLL_inst'
    clk='create_generated_clock -name {clkop_o} -source [get_pins '+path+'/REFCK] -divide_by 1 [get_pins '+path+'/CLKOP]'
    unc='set_clock_uncertainty -setup 0.25 [get_clocks clkop_o]'
    prefix='WARNING <1026001> - map: /work/inputs/bridge.pdc (441) : '
    missing="No pin matched '"+path+"/CLKOP'."
    expected=[prefix+missing,'WARNING <1027013> - map: '+missing,
              prefix+"Can't resolve object '"+path+"/CLKOP' in constraint '"+clk+"'.",
              "WARNING <1011001> - map: Remove invalid constraint '"+unc+"'.",
              "WARNING <1011001> - map: Remove invalid constraint '"+clk+"'."]
    if sorted(diagnostics)!=sorted(expected) or dropped!=[0,2]:return None
    if path.replace('/','.')+'/CLKOP)' in build:return None
    summary=build.split('Dropped constraints are:')
    if len(summary)!=2 or [s.strip() for s in summary[1].strip().splitlines()[:2]]!=[clk,unc]:return None
    vm=folder/DB.parent/'dual_impl.vm'
    references=[line.strip() for line in vm.read_text().splitlines() if 'clkop_o' in line]
    if references!=['wire clkop_o ;','.CLKOP(clkop_o),']:return None
    return dict(port=path+'/CLKOP',vm_sha256=sha(vm),net_references=references,removed=[clk,unc],
                reason='Unused controller PLL output has only a wire declaration and a driver. No mapped load or clock net.')


def mapping(folder,result,issues):
    config=inspect(folder/'inputs')
    result.update(path=str(folder),inputs=config)
    near=check.near_tx(config['physical_inputs'])
    if near:
        require(config['dedicated_apb'] and config['release_cdc'],'Unexpected APB reset/TX clock variant')
        result['near_reset_tx']=dict(sha256=check.NEAR_TX,release_apb_edges=6,
                                     sequencer_holdoff_apb_edges=8)
    if folder.parent.parent.name=='K' and not config['complete_pdc_io']:
        issues.append('K requires explicit generated I/O attributes in PDC')
    for name,value in REVIEWED.items():
        if name=='bridge.pdc' and config['complete_pdc_io']:value=FULL_IO
        if config['dedicated_apb']:
            value=check.APB_FILES.get(name,value)
            if near:value=check.NEAR_TX.get(name,value)
        elif config['release_cdc'] and name=='bridge.pdc':
            value=check.RELEASE
        if config['physical_inputs'].get(name)!=value:issues.append('Review staged input '+name)
    if not config['shared_clock']:issues.append('Tester and PCIe each instantiate the only oscillator')
    if not config['strict_pdc']:issues.append('Incomplete IP clock uncertainty or scalar APB timing')
    build=(folder/'build.log').read_text()
    summary=folder/DB.parent/'dual_impl.mrp'
    mrp=summary.read_text()
    result.update(device=device(mrp),build_sha256=sha(folder/'build.log'),mrp_sha256=sha(summary))
    diagnostics=[line for line in build.splitlines() if re.search(
        r"^(ERROR|CRITICAL) <|^WARNING .*?(?:No (?:pin|port|cell|net|clock) matched|Can.t resolve object|Remove invalid constraint)",line)]
    result.update(diagnostics=diagnostics,ignored_async_reg=build.count("Attribute 'async_reg'"))
    for n in ('warnings','criticals','errors'):
        count=int(single(r'Number of '+n+r':\s*(\d+)',mrp))
        result[n]=count
        if n!='warnings' and count:issues.append(f'Map {n}: {count}')
    dropped=[int(i) for i in re.findall(r'Total number of constraints dropped:\s*(\d+)',build)]
    result['dropped']=dropped
    unused=only_unused_clkop(folder,diagnostics,dropped,build)
    result['unused_controller_clock']=unused
    if unused is None:
        if diagnostics:issues.append('Mapper diagnostics require review')
        if dropped!=[0,0]:issues.append('Postsyn/map constraint totals absent or nonzero')
    required={'PLLs':2,'DDRDLLs':1,'DQSs':4,'ECLKDIVs':1,'ECLKSYNCs':1,'Oscillator':1,
              'PCSs':1,'PCIE Link Layers':1,'IDDR/ODDR/TDDR functions used':121}
    util=result['resources']={}
    for field in ['SLICE registers','LUT4s','Block RAMs','Large RAMs','Multipliers (18x18)','ACC54',*required]:
        pattern=re.escape(field).replace(r'\ ',r'\s+')
        used,cap=single(r'^\s*Number of '+pattern+r':\s+([.\d]+) out of\s+(\d+)',mrp[:10000])
        used,cap=json.loads(used),int(cap)
        util[field]=dict(used=used,capacity=cap)
        if used>cap or used!=required.get(field,used):issues.append(f'{field}: {used} of {cap}')
    other={'PIOs used':61,'PIO pairs used for differential IO':6,'IDDR functions':32,
           'ODDR functions':49,'TDDR functions':40,'PCIELLs configured as x4':1}
    for field,count in other.items():
        actual=int(single(r'^\s*Number of '+field+r':\s+(\d+)\s*$',mrp[:10000]))
        if actual!=count:issues.append(f'{field}: {actual} != {count}')
        other[field]=actual
    result['physical_counts']=other
    clocking=re.findall(r'^\s*Net (\S+): (\d+) loads, .*?\(Driver: Pin (\S+)\)',build,re.M)
    result['clock_drivers']=[dict(net=n,loads=int(count),pin=p) for n,count,p in clocking
                             if p.endswith(('/CLKOS','/CLKOS2','/CLKOP','/DIVOUT','/ECLKOUT','/HFCLKOUT'))]
    for driver in ('u_lpddr4_mc.lscc_lpddr4_mc_inst.u_lp4mem.u_pll.gen_no_refclk_mon.u_PLL.PLL_inst/CLKOS',
                   'u_lpddr4_mc.lscc_lpddr4_mc_inst.u_lp4mem.u1_clock_sync.u0_ECLKDIV.ECLKDIV_inst/DIVOUT',
                   'application.application_pll.lscc_pll_inst.gen_no_refclk_mon.u_PLL.PLL_inst/CLKOS2',
                   'application.application_pll.lscc_pll_inst.gen_no_refclk_mon.u_PLL.PLL_inst/CLKOP',
                   'application.wide.oscillator.OSCA_inst/HFCLKOUT'):
        if not any(p==driver for _,_,p in clocking):issues.append('Missing clock driver '+driver)
    if config['release_cdc']:
        vm=(folder/DB.parent/'dual_impl.vm').read_text()
        result['release_crossings']=check.mapping(folder,vm,mrp,clocking,config['dedicated_apb'],near)
        result['release_phy']=phy.evidence(vm,folder/'inputs',IP,TEST)
    if not re.search(r'postsyn .* -oc Industrial ',build):
        issues.append('Missing industrial postsyn target')
    if 'MAP_PASS certuspro-nx' not in build.splitlines() or not (folder/DB).exists():
        issues.append('Mapping did not complete')
    else:
        result['map_udb_sha256']=sha(folder/DB)


def clocks(section,issues):
    result={}
    groups=re.split(r'^\d+\.\d+\.\d+ Clock "(.+?)"\s*$',section,flags=re.M)
    for name,body in zip(groups[1::2],groups[2::2]):
        if name not in ('codec_clk','dma_clk','ddr_100mhz_i','eclk_w','sclk_o','clkop_o','apb_clk'):continue
        single_domain=body.split('Clock Domain Crossing')[0]
        row={}
        for key,label in [('target','Target'),('actual',r'Actual \(all paths\)')]:
            m=re.search(r'\|\s*'+label+r'\s*\|\s*([\d.]+) ns\s*\|\s*([\d.]+) MHz',single_domain)
            if m:row[key]=dict(period_ns=float(m[1]),frequency_mhz=float(m[2]))
        if '(MPW)' in single_domain:
            row['mpw']=[normalized(line) for line in single_domain.splitlines()
                        if any(s in line for s in ('(MPW)','duty cycle','/WRCLK'))]
        result[name]=row
    for name,target in (('dma_clk',4),('codec_clk',12),('eclk_w',1.875),('sclk_o',7.5)):
        if result.get(name,{}).get('target',{}).get('period_ns')!=target:
            issues.append(f'Missing or unexpected {name} target {target} ns')
    return result


def ddr_endpoints(section,stage,issues):
    body=re.split(r'^\d+\.\d+\s+Endpoint slacks\s*$',section,flags=re.M)[1]
    body=re.split(r'^\d+\.\d+\s+Detailed Report\s*$',body,flags=re.M)[0]
    expected=set()
    for side in ('source','sink'):
        expected.update([f'{side}_release[1]',f'{side}_seen[1]'])
        if stage!='hold_cold':expected.add(f'{side}_seen[0]')
    for side in ('read','write'):
        for i in range(3):
            expected.add(f'{side}_sync[{i}]')
            if stage!='hold_cold':expected.add(f'{side}_meta[{i}]')
    stats={}
    apb={}
    regions=Counter()
    rows=[]
    for line in body.splitlines():
        if '/' in line:
            rows.extend(s for s in re.split(r'[\s{}]+',line.split('|',1)[0]) if '/' in s)
        match=re.search(r'\|\s*(-?[0-9.]+) ns\s*$',line)
        if match:
            slack=float(match[1])
            for pin in rows:
                if '/ddr_stats/' in pin:
                    regions['ddr_stats']+=1
                    if pin.endswith('.ff_inst/DF'):
                        label=pin.split('/ddr_stats/')[1].split('.ff_inst/DF')[0].replace('_reg','')
                        if label in expected:stats[label]=slack
                elif '/encoders/memory/' in pin:regions['codec_memory']+=1
                elif pin.startswith('u_lpddr4_mc/'):
                    regions['lpddr4_mc']+=1
                    if '/i_apb_cdc/u_reset_sync/' in pin and pin.endswith('.ff_inst/DF'):apb[pin]=slack
                elif pin.startswith('u_apb_init_debug/'):regions['apb_init']+=1
            rows.clear()
    missing=sorted(expected-set(stats))
    if missing:issues.append(f'{stage} missing DDR statistics control arcs: {missing}')
    if any(not regions[r] for r in ('codec_memory','lpddr4_mc','apb_init')):
        issues.append(f'{stage} DDR endpoint hierarchy missing')
    if stage!='hold_cold' and not any('src_to_dest_rstn.ff_inst/DF' in a for a in apb):
        issues.append(f'{stage} missing scalar APB reset destination')
    return dict(pin_counts=dict(regions),stats_endpoint_slack_ns=stats,apb_reset_slack_ns=apb)


def constraints(rows,issues,unused):
    # Generated clocks, vendor uncertainty and both CDC limits must survive
    # timing annotation. Radiant canonicalizes argument order and decimals.
    names={}
    for name,setup in (('eclk_w',0.150),('clkop_o',0.250),('sclk_o',0.250),('codec_clk',0.05),('dma_clk',0.05)):
        if name=='clkop_o' and unused:
            if any('clkop_o' in r for r in rows):issues.append('Removed clock present in timing report')
            continue
        clock=[r for r in rows if r.startswith('create_generated_clock -name {'+name+'}')]
        uncertainty=[r for r in rows if r.startswith('set_clock_uncertainty ') and ('get_clocks '+name+']') in r]
        if len(clock)!=1 or len(uncertainty)!=1 or not re.search(r' '+re.escape(str(setup))+r'0* ',uncertainty[0]):
            issues.append('Missing or altered generated clock uncertainty '+name)
        names[name]=clock+uncertainty
    for src,dst,delay in [('dma_clk','codec_clk',3.85),('codec_clk','dma_clk',11.85)]:
        match=[r for r in rows if r.startswith('set_max_delay -from [get_clocks '+src+'] -to [get_clocks '+dst+']')
               and ('-datapath_only '+str(delay)) in r]
        if len(match)!=1:issues.append(f'Missing CDC limit {src} to {dst}')
    if not any(r.startswith('create_clock -name {ddr_100mhz_i} -period 10 ') for r in rows):
        issues.append('AB19 reference not timed')
    return dict(generated=names,command_counts=dict(Counter(r.split()[0] for r in rows)))


def timing(text,result,issues,unused=False,release=False,split=False,near=False):
    result['device']=device(text)
    rows,unconstrained=sections(text)
    result['sdc']=constraints(rows,issues,unused)
    if release:result['sdc']['release']=check.sdc(rows,split)
    if near:
        require(release and split,'APB head without release checks')
        require(not any('apb_rst_head' in row or 'apb_rst_pipe' in row for row in rows),
                'Unexpected APB reset timing override')
    result['unconstrained']=unconstrained
    if not re.search(r'1\.5  Combinational Loop\s+=+\s+None\b',text):
        issues.append('Combinational loop report requires review')
    mpw=[normalized(s) for s in text.splitlines() if re.search(r'\b[1-9]\d*\s+MPW Errors?',s,re.I)]
    result['mpw_errors']=mpw
    if mpw:issues.append('Minimum pulse width violation')
    result['coverage_pct']=float(single(r'^Constraint Coverage:\s+([\d.]+)%\s*$',text))
    reports=re.findall(
        r'^\s*(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s+'
        r'Timing Errors:\s+(\d+) endpoints;\s+Total Negative Slack:\s+(-?[.\d]+) ns',text,re.M)
    marks=list(re.finditer(r'^\d+\s+(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s*$',text,re.M))
    require(tuple(row[:3] for row in reports)==CORNERS and tuple(m.groups() for m in marks)==CORNERS,
            'Three expected timing corners missing or misordered')
    result['corners']={}
    for i,stage in enumerate(STAGES):
        err,tns=reports[i][3:]
        section=text[marks[i].end():marks[i+1].start() if i<2 else None]
        record=result['corners'][stage]=dict(errors=int(err),tns_ns=float(tns))
        if stage!='hold_cold':record['clocks']=clocks(section,issues)
        if release:
            record['release']=check.endpoints(section,stage,split,near)
            if split and stage!='hold_cold' and record['clocks'].get('apb_clk',{}).get('target',{}).get('period_ns')!=16:
                issues.append('APB timing target is not 16 ns')
        record.update(endpoint_info(section,stage))
        if int(err) or float(tns) or record['worst']['slack_ns']<0:issues.append(f'Timing failed for {stage}')
        if record.get('missing_control_pins') or record['rows']<=100:issues.append(f'Incomplete endpoints {stage}')
        record['ddr']=ddr_endpoints(section,stage,issues)


def connections(folder,coverage,issues,release=False,reset_path='application/wide.tx_adapter/reset_n_i'):
    text=(folder/'timing.log').read_text()
    ignored,counted,covered=map(int,single(r'Connections ignored\s+(\d+)\s+counted\s+(\d+)\s+covered\s+(\d+)',text))
    uncovered=[normalized(l) for l in (folder/'uncoveredConn.log').read_text().splitlines() if l.strip()]
    if counted-covered!=len(uncovered) or abs(covered/counted*100-coverage)>.000101:
        issues.append('Connection counts and coverage disagree')
    control=json.loads((ROOT/'review/control.json').read_text())
    old=Counter(physical_terms(control['uncovered_connections']))
    actual=Counter(physical_terms(uncovered))
    inventory=None
    if release:
        inventory=phy.compare(old,actual,reset_path)
        added=inventory['added']
        missing=inventory['missing']
    else:
        added=list((actual-old).elements())
        missing=list((old-actual).elements())
    if added or missing:issues.append('Uncovered physical terminal changes require review')
    arcs=Counter()
    cdc=(folder/'cdcRegisters.log').read_text()
    if release:inventory['response_cdc_pins']=check.registers(cdc,bounded=True)
    for line in cdc.splitlines():
        if not line.strip():continue
        m=re.fullmatch(r'(\S+)\s+(\S+)\s+from\s+(\S+)\s+to\s+(\S+)',line.strip())
        require(m,'Unknown CDC report format '+line)
        arcs[m[3]+' -> '+m[4]]+=1
    if not arcs['dma_clk -> codec_clk'] or not arcs['codec_clk -> dma_clk']:
        issues.append('Missing DMA/codec CDC register groups')
    return dict(ignored=ignored,counted=counted,covered=covered,uncovered=uncovered,
                added=added,missing=missing,cdc_registers=dict(arcs),release_inventory=inventory)


def route(folder,mapped,result,issues,before_drc):
    import pads
    result.update(path=str(folder),seed=(folder/'seed').read_text().strip())
    if sha(folder/DB)!=mapped['map_udb_sha256']:issues.append('Route UDB does not match map')
    par=(folder/'par.log').read_text()
    if not all('par done!' in s for s in (par,(folder/'routed.par').read_text())):issues.append('PAR incomplete')
    result['par']={m[1]:m[2] for m in re.finditer(r'^PAR_SUMMARY::(.+?) = (.+)$',par,re.M)}
    for key,value in [('Number of errors','0'),('Number of unrouted conns','0'),('Run status','Completed')]:
        if result['par'].get(key,'').strip()!=value:issues.append('PAR '+key)
    if single(r'Total number of constraints dropped:\s*(\d+)',par)!='0':
        issues.append('PAR dropped constraints')
    result['par_warnings']=[line for line in par.splitlines() if re.match(r'^(WARNING|ERROR|CRITICAL) <',line)]
    if any(s.startswith(('CRITICAL','ERROR')) for s in result['par_warnings']):
        issues.append('PAR errors or critical warnings')
    reports=['par.log','routed.par','routed.pad','routed.udb','routed.twr','timing.log','uncoveredConn.log','cdcRegisters.log']
    result['hashes']={name:sha(folder/name) for name in reports}
    try:result['pads']=pads.verify(folder/'routed.pad',issues,mapped['inputs']['complete_pdc_io'])
    except (ValueError,IndexError,KeyError) as exc:issues.append('Pad audit '+str(exc))
    result['timing']={}
    timing((folder/'routed.twr').read_text(),result['timing'],issues,mapped['unused_controller_clock'],
           mapped['inputs']['release_cdc'],mapped['inputs']['dedicated_apb'],'near_reset_tx' in mapped)
    result['connections']=connections(folder,result['timing']['coverage_pct'],issues,'release_phy' in mapped,
                                      mapped.get('release_phy',{}).get('reset_path'))
    if (folder/'route.status').read_text().strip()!='0':issues.append('Nonzero route/timing command exit')
    if not before_drc:
        if 'drc returned with no errors or warnings' not in (folder/'drc.log').read_text():issues.append('DRC not clean')
        bitgen=(folder/'bitgen.log').read_text()
        if 'Bitstream generation complete!' not in bitgen:issues.append('Bitgen incomplete')
        result['bitgen_messages']=[s for s in bitgen.splitlines() if re.match(r'^(WARNING|ERROR|CRITICAL) <',s)]
        for name in ('drc.log','bitgen.log','routed.bit'):
            if not (folder/name).stat().st_size:issues.append('Empty '+name)
            result['hashes'][name]=sha(folder/name)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--map',required=True,type=Path)
    ap.add_argument('route',nargs='?',type=Path)
    ap.add_argument('--before-drc',action='store_true')
    a=ap.parse_args()
    issues=[]
    result=dict(scope='map' if not a.route else 'through STA' if a.before_drc else 'through bitgen',
                checks={p:sha(HERE/p) for p in ('report.py','audit.py','strict.py','extract.tcl','pads.py','cdc/check.py','cdc/stage.py','cdc/apb.py','cdc/phy.py')},
                issues=issues,map={})
    try:
        mapping(a.map.resolve(),result['map'],issues)
        if a.route:
            result['route']={}
            route(a.route.resolve(),result['map'],result['route'],issues,a.before_drc)
    except (OSError,ValueError,IndexError,KeyError,ZeroDivisionError,subprocess.CalledProcessError) as exc:
        issues.append(str(exc))
    result['status']='FAIL_OR_INCOMPLETE' if issues else 'PASS_IN_SCOPE'
    result['limits']='Physical reports only. Independent DMA provenance, CDC design, licensing, electrical and board checks remain separate.'
    print(json.dumps(result,indent=2))
    return int(bool(issues))


if __name__=='__main__':sys.exit(main())
