"""Compare the same video payload budget on old and new images and retain the original 800 reference."""
from results import *
from pilot.astra.settings import CURRENT
from improve.terra.settings import PARAMS as previous

def take(group,**kw):
    r,=[v for v in group if all(v[k]==x for k,x in kw.items())]
    return r

def compare():
    assert CURRENT==previous
    for k in ('previous_camera','final_receiver','final_summary','final_receiver_clips','final_hardware'):
        report.write(k.replace('final_', 'original_'), read(ROOT/'improve/results'/(k+'.json')))
    comparisons=[];goals=[];diffs=[];net=[]
    for a in 'FH':
        for s in ('control','final'):
            for ep in read(OUT/(s+'_sessions.json')):
                if ep['arch']!=a:continue
                rec=N/ep['file']
                rx=read(rec/'receiver.json')
                assert rx['current_params']==list(CURRENT)
                assert rx['av1_bps']==784000
                net.append(dict(arch=a,run=s,scene=ep['scene'],mild_fraction=rx['mild_fraction'],
                    frames=ep['frames'],cuts=ep['cuts'],keys=ep['keys'],aq9=sum((int(r['frame_id'])>>40)&15==9 for r in csv.DictReader((rec/'stream.csv').open()))))
        for scope in ('full_flight','holdout_flight','full_suite','holdout_suite'):
            def scope_of(r):return take(r,arch=a,scope=scope)
            for stem in ('original','control','final'):
                out=scope_of(read(OUT/(stem+'_summary.json')))
                assert out['packets']==(2250 if scope.endswith('flight') else 14850)
                assert out['decoder_drops']==out['encode_skips']==0
                for process in (['filter'] if stem=='original' else ['current','filter']):
                    q=take(read(OUT/(stem+'_receiver.json')),arch=a,scope=scope,process=process)
                    assert out['scored_frames']==q['frames']
                    comparisons.append(dict(arch=a,run=stem,net=800 if stem=='original' else 784,
                        display='fixed' if stem=='original' or process=='current' else 'regional',scope=scope,
                        entry=out['entry'],frames=q['frames'],kbps_whole=out['kbps'],fps_whole=out['receipt_fps'],
                        vmaf=out['held_vmaf'],neg=out['held_neg'],ssim=out['held_ssim'],unfiltered50=out['d50_vmaf'],
                        **{k:q[k] for k in ['d50_vmaf','d50_neg','d50_ssim','delay_p95','late','after5','repeats',
                            'receiver_p95','object_match','object_ref','word_match','word_ref','track_match','track_ref']}))
        for display in ('fixed','regional'):
            def get(scope):return take(comparisons,arch=a,scope=scope,run='final',display=display)
            h=get('holdout_flight')
            f=get('full_flight')
            u=get('full_suite')
            worst=max(x['delay_p95'] for x in read(OUT/'final_receiver_clips.json')
                if x['arch']==a and x['scene'] in ('01','02') and x['process']==('current' if display=='fixed' else 'filter') and x['scope']=='full_clip')
            targets=[h['d50_vmaf']>=23,h['d50_ssim']>=.690,worst<42,f['late']==0]
            goals.append(dict(arch=a,display=display,reserved_vmaf=h['d50_vmaf'],reserved_neg=h['d50_neg'],
                reserved_ssim=h['d50_ssim'],flight_p95_ms=f['delay_p95'],worst_flight_p95_ms=worst,flight_late=f['late'],
                suite_p95_ms=u['delay_p95'],suite_late=u['late'],targets=sum(targets),all_pass=all(targets)))
        for scope in ('full_clip','holdout_clip'):
            for i in PICS:
                def view(src,proc):return take(read(OUT/(src+'_receiver_clips.json')),arch=a,scene=i,scope=scope,process=proc)
                new=view('final','filter')
                for basis,old in [('original800',view('original','filter')),('control784',view('control','current')),
                                  ('same_stream',view('final','current'))]:
                    diffs.append(dict(arch=a,scope=scope,scene=i,name=PICS[i]['name'],basis=basis,
                        **{k:new[k]-old[k] for k in ('d50_vmaf','d50_neg','d50_ssim','delay_p95','late','track_match','object_match','word_match')}))
    for stem,data in [('comparison',comparisons),('targets',goals),('changes_by_clip',diffs),('allocation',net)]:
        report.write(stem,data)
    for r in goals:print(r)
if __name__=='__main__':compare()
