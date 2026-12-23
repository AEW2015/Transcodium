"""Read-only check of retained receipts. Requires no media or hardware."""
import csv,json,hashlib,statistics as st
from pathlib import Path
from report import binhash
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OUT=HERE/'results'
PAIR=OUT/'paired'
candidate='a15g1c5-90'
base='a0g5c0-90'
def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def read(f):return json.loads(f.read_text())
def rows(f):return list(csv.DictReader(f.read_text().splitlines()))
def main():
    assert not [p for p in HERE.rglob('*') if p.suffix in {'.obu','.i420','.raw','.ivf','.yuv','.mp4'}]
    assert not list((HERE/'build').glob('tmp*'))
    assert (OUT/'selector.log').read_text().startswith('PASS ')
    sel=sha(HERE/'aligned_sad.sv')
    assert sel=='c080f36bb210a50a64b8455341d930cac13de1a101b51ecaa33a9fbe08c3e6ac'
    for arch in ('F','H'):
        assert sel==sha(ROOT/arch/'build/map_mix/inputs/aligned_sad.sv')
    for build in ('joint','paired'):
        d=HERE/'build'/build
        for line in (d/'sources.sha256').read_text().splitlines():
            h,name=line.split()
            assert sha(d/'rtl'/name)==h
            if name.endswith('.sv') and name!='SP512K.sv' and not name.startswith('..'):
                assert sha(ROOT/'F/build/map_mix/inputs'/name)==h
    combined=binhash(HERE/'build/paired/obj/Vcore')
    assessment=rows(PAIR/candidate/'summary.csv')
    comparisons=rows(PAIR/candidate/'comparison.csv')
    assert len(comparisons)==16
    counts={'baseline':0,'candidate':0}
    for i in range(1,17):
        scene=f'{i:02}'
        anchor=read(ROOT/'duel/sol/runs/final-90'/scene/'encode.json')
        pair=read(PAIR/candidate/scene/'pair.json')
        assert pair['scene']==scene and pair['pair_csv']==sha(PAIR/candidate/scene/'pair.csv')
        contrast=comparisons[i-1]
        assert contrast['scene']==scene
        for k in ('choice_changed','both_explicit','new_to_zero','new_to_nearest','other_to_new'):
            assert int(contrast[k])==pair[k]==sum(int(r[k]) for r in rows(PAIR/candidate/scene/'pair.csv'))
        for arm,name in ((base,'baseline'),(candidate,'candidate')):
            d=PAIR/arm/scene
            m=read(d/'encode.json')
            assert m['csv']==sha(d/'frames.csv') and m['core']==combined and m['pictures']==90
            assert m['last_bytes']==487424*90 and set(m['decoders'])=={'libdav1d','libaom-av1'}
            assert m['choices_sha256']==pair['control_hash' if arm==base else 'candidate_hash']
            assert all(m[k]==anchor[k] for k in ('native_sha256','conditioned_sha256','key_frames'))
            if arm==base:
                assert m['identical_to_archived_sol']
                assert all(m[k]==anchor[k] for k in ('obu_sha256','decoded_sha256','frame_record_hashes_sha256'))
            if i<=2:assert m['verified_against_joint']
            frames=rows(d/'frames.csv')
            assert len(frames)==90
            for j,r in enumerate(frames):
                n=int(r['searches'])
                assert int(r['frame'])==j and int(r['columns'])==144*n and n==(0 if j in anchor['key_frames'] else 1792)
                counts[name]+=n
                assert int(r['changed'])==sum(int(r[k]) for k in ('to_zero','to_nearest','to_new'))
                if arm==base:assert all(int(r[k])==0 for k in ('changed','reordered','changed_g5'))
                assert int(r['bytes'])*30<=100000
                if j>=29:assert int(r['rolling_30'])==sum(int(z['bytes']) for z in frames[j-29:j+1])<=100000
            for k in ('vmaf','neg','float_ssim'):
                assert round(st.mean(float(r[k]) for r in frames),6)==m['stats'][k]
    assert len(assessment)==4 and counts['candidate']==counts['baseline']
    for arm,r in zip(('baseline','candidate'),assessment[2:],strict=True):
        assert r['scene']=='all' and int(r['frames'])==1440 and int(r['windows'])==976
        assert int(r['checked_blocks'])==counts[arm] and int(r['ref_columns'])==144*counts[arm]
        assert int(r['rolling_excess'])==0 and int(r['frame_excess'])==0
    print('PASS 16 matched prefixes, 2 arms, 2880 frames, 1952 sliding windows, %d motion decisions, no retained media.'%sum(counts.values()))
if __name__=='__main__':main()
