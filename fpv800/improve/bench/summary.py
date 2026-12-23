import sys,json
from pathlib import Path
d=Path(__file__).resolve().parent.parent/'results'
def load(stem):return json.loads((d/(stem+'.json')).read_text())
def pr(r,fields):print(*(round(r[k],4)if isinstance(r[k],float) else r[k] for k in fields.split()))
for stem in sys.argv[1:]:
 print(stem)
 for r in load(stem+'_summary'):
  pr(r,'arch scope d50_vmaf d50_neg d50_ssim track_match object_match word_match kbps dma_p95 service_p95 delay_p95 delay_max late after5')
 for r in load(stem+'_receiver'):
  if r['scope'] in ('holdout_flight','full_suite') and r['process']!='copy':
   pr(r,'arch scope process d50_vmaf d50_neg d50_ssim track_match object_match word_match receiver_p95 delay_p95 late after5')
