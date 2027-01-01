"""Recalculate all reported measurements and render vector figures from raw CSV."""
import csv
import json
import math
from pathlib import Path
import statistics as stats
import xml.etree.ElementTree as ET
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

BASE=Path(__file__).resolve().parents[1]
LABELS={'hash_only':'Hash only','authorized_hash':'Authorization + hash','full':'Full signed','full_one_pass':'Full, one pass'}
COLORS=['#8a939d','#4798b6','#174b6a','#c08b3f']

def read(name):
    with (BASE/'results'/name).open(encoding='utf-8') as f:return list(csv.DictReader(f))

def truth(row,key):return row[key]=='True'

def wilson(k,n):
    z=1.96;p=k/n;den=1+z*z/n
    center=(p+z*z/(2*n))/den
    half=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return [center-half,center+half]

def savefig(name):
    plt.savefig(BASE/'figures'/f'{name}.pdf',bbox_inches='tight')
    plt.savefig(BASE/'figures'/f'{name}.svg',bbox_inches='tight')
    plt.savefig(BASE/'figures'/f'{name}.png',dpi=180,bbox_inches='tight')
    plt.close()

def main():
    assert abs(wilson(12,12)[0]-.7575)<.001
    raw=read('retrieval.csv');access=read('access.csv');integrity=read('integrity.csv')
    results={}
    for mode in LABELS:
        rows=[r for r in raw if r['mode']==mode]
        # Repetitions measure timing, not independent quality observations.
        first=[r for r in rows if r['repeat']=='0']
        positive=[r for r in first if r['expected']];negative=[r for r in first if not r['expected']]
        for q in range(14):
            observations=[r for r in rows if int(r['query_id'])==q]
            assert len(set((r['ranked'],r['status'],r['evidence']) for r in observations))==1
        latency=[float(r['pipeline_ms']) for r in rows]
        results[mode]=dict(n_queries=len(first),n_timings=len(rows),top1=sum(truth(r,'top1') for r in positive),
            recall3=sum(truth(r,'recall3') for r in positive),mrr3=stats.mean(float(r['rr']) for r in positive),
            answered=sum(r['status']=='evidence_found' for r in positive),
            relevant_returned=sum(truth(r,'relevant_evidence_returned') for r in positive),
            abstained=sum(r['status']=='insufficient_evidence' for r in negative),
            pipeline_median_ms=stats.median(latency),pipeline_p95_ms=float(np.percentile(latency,95)),
            retrieval_median_ms=stats.median(float(r['retrieval_ms']) for r in rows),
            retrieval_p95_ms=float(np.percentile([float(r['retrieval_ms']) for r in rows],95)),
            mean_iterations=stats.mean(int(r['iterations']) for r in first))
    auth={}
    for mode in list(LABELS)[:3]:
        rows=[r for r in access if r['mode']==mode];bad=[r for r in rows if not truth(r,'expected_allowed')]
        auth[mode]=dict(total=len(rows),forbidden=len(bad),exposed=sum(truth(r,'unauthorized_exposure') for r in bad),
            forbidden_provider_calls=sum(int(r['provider_calls']) for r in bad),
            allowed_returned=sum(int(r['returned'])>0 for r in rows if truth(r,'expected_allowed')))
    integ={}
    for mode in ['authorized_hash','full']:
        selected=[r for r in integrity if r['mode']==mode]
        integ[mode]={v:dict(n=len(rs:=[r for r in selected if r['variant']==v]),detected=sum(truth(r,'detected') for r in rs),
            accepted=sum(int(r['accepted'])>0 for r in rs)) for v in dict.fromkeys(r['variant'] for r in selected)}
    tree=ET.parse(BASE/'results/pytest.xml')
    suite=tree.getroot().find('testsuite')
    summary=dict(retrieval=results,access=auth,integrity=integ,boundaries=read('boundaries.csv'),
        descriptive_wilson95=dict(top1_12_of_12=wilson(12,12),answer_8_of_12=wilson(8,12)),
        tests={k:suite.attrib[k] for k in ['tests','failures','errors','skipped','time']})
    (BASE/'results/summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    with (BASE/'results/summary.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['mode']+list(results['full']));w.writeheader()
        w.writerows(dict(mode=m,**r) for m,r in results.items())
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.spines.top':False,'axes.spines.right':False,'pdf.fonttype':42})
    fig,axes=plt.subplots(1,2,figsize=(7.1,2.35))
    vals=[auth[m]['exposed'] for m in list(LABELS)[:3]]
    bars=axes[0].bar(range(3),vals,color=COLORS[:3])
    axes[0].set_xticks(range(3),['Hash\nonly','Auth.\n+ hash','Full\nsigned'])
    axes[0].set_ylim(0,108);axes[0].set_ylabel('Forbidden queries returning evidence')
    axes[0].bar_label(bars,labels=[f'{x}/93' for x in vals],padding=3)
    axes[0].set_title('(a) Role/store violations')
    protected=['text_stale_hash','text_rehashed','source_rehashed','version_rehashed','scope_rehashed','missing_manifest','corrupt_manifest']
    vals=[sum(integ[m][v]['detected'] for v in protected) for m in ['authorized_hash','full']]
    bars=axes[1].bar(range(2),vals,color=COLORS[1:3])
    axes[1].set_xticks(range(2),['Authorization\n+ hash','Full\nsigned']);axes[1].set_ylim(0,49)
    axes[1].bar_label(bars,labels=[f'{x}/42' for x in vals],padding=3)
    axes[1].set_ylabel('Detected protected-field/manifest cases');axes[1].set_title('(b) Integrity ablation')
    fig.tight_layout(w_pad=2);savefig('controls')
    fig,axes=plt.subplots(1,2,figsize=(7.1,2.45))
    for mode,color in zip(LABELS,COLORS):
        x=np.sort([float(r['pipeline_ms']) for r in raw if r['mode']==mode])
        axes[0].plot(x,np.arange(1,len(x)+1)/len(x),label=LABELS[mode],color=color,linewidth=1.4)
    axes[0].set_xlabel('Warm pipeline latency (ms)');axes[0].set_ylabel('Empirical cumulative proportion')
    axes[0].legend(fontsize=7,loc='lower right');axes[0].set_title('(a) 280 calls per configuration')
    vals=[results['full']['top1'],results['full']['answered'],results['full_one_pass']['answered']]
    bars=axes[1].bar(range(3),vals,color=[COLORS[2],COLORS[2],COLORS[3]])
    axes[1].set_xticks(range(3),['Rank 1\nrelevant','Evidence\n3 passes','Evidence\n1 pass']);axes[1].set_ylim(0,14)
    axes[1].set_ylabel('Positive queries (n = 12)');axes[1].bar_label(bars,labels=[f'{x}/12' for x in vals],padding=3)
    axes[1].set_title('(b) Retrieval versus evidence return')
    fig.tight_layout(w_pad=2);savefig('latency_quality')
    macros={'FullMedian':f"{results['full']['pipeline_median_ms']:.2f}",'FullP':f"{results['full']['pipeline_p95_ms']:.2f}",
            'AuthMedian':f"{results['authorized_hash']['pipeline_median_ms']:.2f}",
            'OneMedian':f"{results['full_one_pass']['pipeline_median_ms']:.2f}",
            'Overhead':f"{results['full']['pipeline_median_ms']-results['authorized_hash']['pipeline_median_ms']:.2f}"}
    (BASE/'results/metrics.tex').write_text('\n'.join('\\newcommand{\\'+k+'}{'+v+'}' for k,v in macros.items())+'\n')
    table=''
    for mode,r in results.items():
        table+=f"{LABELS[mode]} & {r['top1']}/12 & {r['answered']}/12 & {r['abstained']}/2 & {r['pipeline_median_ms']:.2f} & {r['pipeline_p95_ms']:.2f} \\\\\n"
    (BASE/'results/retrieval_table.tex').write_text(table+'\\bottomrule\n')
    print(json.dumps(results,indent=2))

if __name__=='__main__':main()
