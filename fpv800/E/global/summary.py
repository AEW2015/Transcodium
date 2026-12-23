"""Refresh the study summary from the independently checked per-scope counts."""
from pathlib import Path
import csv
import json
import os
os.nice(max(0,19-os.nice(0)))
if hasattr(os,'sched_setaffinity'):
    os.sched_setaffinity(0,{max(os.sched_getaffinity(0))})
HERE=Path(__file__).resolve().parent
def read(scope):
    with (HERE/f'{scope}-segments.csv').open() as f:return {row['scope']:row for row in csv.DictReader(f)}
def table(label,row):
    fields=['global9_pct','previous9_pct','fine81_pct','local9_pct','local9_gain2_pct']
    return '| '+label+' | '+f"{int(row['inter']):,} | "+' | '.join(f'{float(row[k]):.2f}%' for k in fields)+' |'
def main():
    res=json.loads((HERE/'results.json').read_text())
    C,D=read('boardC-full'),read('boardD-extended')
    records=res['groups']['boardC-full']
    body=['## Measured luma SAD reduction','',
          '| Scope | Inter pictures | Global ±16 | Reuse prior ±16 | Global ±8 by 2 | Local ±16 | Local with gate 2 |',
          '|---|---:|---:|---:|---:|---:|---:|']
    for label,c in [('C full',C),('D windows',D)]:
        for desc,key in [(', all 16','all'),(', POV 01–04','pov_01_04'),(', article 16','article')]:
            body.append(table(label+desc,c[key]))
    body+=['',f"""C covers {records['pictures']:,} source pictures and {records['visible_blocks']:,} visible inter patches. Reusing the previous aligned displacement increased SAD relative to center on {records['global_prior_worse']:,} pictures. Using the finer previous displacement increased SAD on {records['fine_prior_worse']:,}. The full-picture minimum needs the entire current input. Reusing a past estimate avoids that dependency but can carry motion through a change of direction.""",'',
       f"""A global default plus local corrections needed {records['corrections']:,} correction decisions compared with {records['nonzero_gain2']:,} nonzero choices for the gated local search, a {float(C['all']['correction_delta_pct']):.2f}% decrease in count. Their pooled reductions were {records['global_plus_local_pct']:.2f}% and {records['local9_gain2_pct']:.2f}%, respectively. For the 15 full files excluding the scrolling article, the aligned global gain was {float(C['exclude_article']['global9_pct']):.2f}%. A whole-picture search is difficult to justify on that evidence alone.""",'',
       """The segment tables retain the benchmark's four fixed groups of four clips and an exclusion of title 16 as a sensitivity check. [C segments](boardC-full-segments.csv) and [D segments](boardD-extended-segments.csv) include the correction-count comparison.""",'',
       f"""The CPU analysis used one logical CPU at niceness {res['nice']}. Its wall time was {res['wall_s']:.1f} s and CPU time including decoder children was {res['cpu_s']:.1f} s. Sum of the analyzer and largest child peak resident sizes was {res['peak_rss_conservative_kib']/1024:.1f} MiB.""",'']
    path=HERE/'README.md'
    s=path.read_text()
    head=s.split('## Measured luma SAD reduction')[0].split('## What the numbers mean')[0]
    tail=s[s.index('## What the numbers mean'):]
    path.write_text(head+'\n'.join(body)+'\n'+tail)
if __name__=='__main__':main()
