"""Assemble local reports from measured data, using only reviewed board receipts."""
from totals import *
import re
import shutil

def inputs():
    assert len(SCENES)==17
    shutil.copyfile(U/'manifest.csv',D/'manifest.csv')
    shutil.copyfile(U/'suite.csv',D/'suite.csv')
    rows=list(csv.DictReader((D/'manifest.csv').open()))
    assert sum(int(q['frames']) for q in rows)==14850
    assert len(rows)==16 and all(q['video']==SCENES[q['id']] for q in rows)
    data=[]
    for h in (360,480):
        for name in ('baseline','clean','detail'):
            if name=='baseline':
                group=[jread(E/'sim'/f'B-{h}p30'/i/'score.json') for i in list(SCENES)[:-1]]
                v,s='held_vmaf','held_ssim'
            else:
                group=[jread(E/'filters'/f'{name}-{h}-{i}.json') for i in list(SCENES)[:-1]]
                v,s='vmaf','ssim'
            t=summarize(group)
            data.append(dict(lines=h,filter=name,VMAF=mean(q[v] for q in group),SSIM=mean(q[s] for q in group),
                tracks=t['track_match'],boxes=t['object_match'],words=t['word_match'],POV_VMAF=mean(q[v] for q in group[:4])))
    savecsv(D/'filters.csv',data)
    ctl=[jread(E/'control'/i/'summary.json') for i in SCENES]
    savecsv(D/'control.csv',[dict(scene=i,video=SCENES[i],n=row['count'],lowest_lane_kbps=row['kbps'][-1],
        input_processed_per_s=row['fps'],ready_p95_ms=row['raw_to_packet_ms'][1]) for i,row in zip(SCENES,ctl)])
    print('Control lowest lane',min(x['kbps'][-1] for x in ctl[:-1]),max(x['kbps'][-1] for x in ctl[:-1]))
def implementation():
    rows=[];notes=[]
    for a,m,parent in [('A','A','A/build/route'),('B','B2','B/build/route2')]:
        sessions=sorted(E.glob(f'session-{a}-*/rollback-receipt.json'))
        info=jread(ROOT/f'review/map-{m}.json')
        tag='map'
        timing={}
        if sessions:
            folder=sessions[0].parent
            info=jread(folder/'audit.json')
            route=info['route']
            parent=route['path']
            tag='seed 5' if Path(parent).name in ('route','route2') else Path(parent).name
            trial=jread(folder/'trial-receipt.json'); restore=jread(sessions[0])
            for rec in (trial,restore):
                assert rec['exit']==0 and rec['load_verified'] and not rec['flash_programmed']
            assert trial['sha256']==route['hashes']['routed.bit']
            assert restore['sha256']=='0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9'
            assert route['same_sdc'] and route['same_unconstrained'] and len(route['connections']['uncovered']) in (9,10)
            for k,v in route['corners'].items():timing[k+'_ns']=v['worst']['slack_ns']
            timing['cover_pct']=route['constraint_coverage_pct']
            for row in (E/'board').glob(a+'-*/*/encode.json'):
                assert jread(row)['image']==trial['sha256']
            shutil.copyfile(folder/'audit.json',D/f'route-{a}.json')
            notes.append('**'+a+'** used '+tag+' with bitstream `'+trial['sha256']+'`. The session log is `'+str(folder.relative_to(ROOT))+'`.')
        else:
            notes.append('**'+a+'** has mapped data only in this table. No hardware run is claimed for this design.')
        assert not info['issues']
        pack=re.search(r'^\s*SLICE\s+(\d+)/39936', (Path(parent)/'routed.par').read_text(),re.M)
        res=info['map']['resources']
        value=lambda k:res[k]['used']
        rows.append(dict(design=a,stage=tag,LUT4=value('LUT4s'),FF=value('SLICE registers'),slices=int(pack[1]),
                         EBR=value('Block RAMs'),LRAM=value('Large RAMs'),MULT9=int(value('Multipliers (18x18)')*2),ACC54=value('ACC54'),**timing))
    savecsv(D/'implementation.csv',rows)
    notes.insert(0,"The LFCPNX-100-9LFG672I provides 79,872 LUT4s and FFs, 39,936 slices, 208 EBR, 7 LRAM, 312 MULT9 equivalents and 78 ACC54. Both designs also use one PLL and the PCIe block. The packed slice fraction describes placement pressure. The logical LUT count describes mapped logic.")
    if any('cover_pct' in r for r in rows):
        notes.insert(1,"Board-tested routes passed the 250 MHz DMA and 83⅓ MHz codec constraints with zero failed timing endpoints and zero unrouted connections. The table shows the lowest reported slack for setup at 100 °C and −40 °C and hold at −40 °C. DRC passed. The uncovered pins matched the reviewed shell after expanding the grouped reset entry. Radiant may print the same two reset pins together or separately. The PCIe status wire also has a hierarchy alias. The review preserves the raw rows. Radiant ignored 124 async_reg attributes in each build. Static timing and the FIFO endpoint checks do not establish metastability MTBF. The bench used volatile SRAM and restored the recorded r7s8 image after each session.")
    if all('cover_pct' in r for r in rows):
        notes.append("The isolated B retest used the same bitstream and stock driver. Its [separate reference check](../review/confirm-last.json) covers another 3,420 pictures. All three programming sessions have verified rollback receipts. The live source and FPGA are separate devices.")
        notes.append("The alternate placement seeds failed setup and were excluded from hardware. A seed 8 missed four hot endpoints with worst slack −0.080 ns. B seed 8 missed one reset endpoint at both temperatures with worst slack −0.372 ns hot and −0.133 ns cold. These failures make placement and rerunning full timing checks important when changing this design.")
        notes.append("All 7,886 A hardware pictures matched the encoder model byte for byte, including 450 re-encodes of live inputs. Only 10 of 219 complete B file streams matched the ideal-interface model. DMA changes the timing of feedback to B’s rate controller. Every one of the 7,833 full B reference pictures matched the padded reconstruction from both independent decoders. See [A checks](../A/experiments/board-parity.json) and [B checks](../review/board-last.json).")
    notes.append("The [independent implementation review](../review/README.md) describes the constraint set, residual coverage gaps, fixed transfers and controller backpressure.")
    (D/'implementation.md').write_text('\n\n'.join(notes)+'\n')
if __name__=='__main__':
    inputs()
    implementation()
