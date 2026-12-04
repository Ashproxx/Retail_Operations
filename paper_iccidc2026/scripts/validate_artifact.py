"""Check preserved results, citations, source hashes and the compiled PDF."""
import csv
import hashlib
import json
from pathlib import Path
import re
import pymupdf

BASE=Path(__file__).resolve().parents[1]
ROOT=BASE.parent if (BASE.parent/'app').is_dir() else BASE/'source_snapshot'

def rows(name):
    with (BASE/'results'/name).open(encoding='utf-8') as f:return list(csv.DictReader(f))

def main():
    summary=json.loads((BASE/'results/summary.json').read_text())
    env=json.loads((BASE/'results/environment.json').read_text())
    for name,expected in [('access.csv',384),('retrieval.csv',1120),('integrity.csv',108),('boundaries.csv',13)]:
        assert len(rows(name))==expected,(name,len(rows(name)))
    assert summary['tests']['tests']=='210'
    assert all(summary['tests'][k]=='0' for k in ['failures','errors','skipped'])
    for path,expected in env['source_hashes'].items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==expected,path
    tex=(BASE/'main.tex').read_text(encoding='utf-8');bib=(BASE/'references.bib').read_text(encoding='utf-8')
    cited={k.strip() for group in re.findall(r'\\cite\{([^}]+)\}',tex) for k in group.split(',')}
    keys=set(re.findall(r'@\w+\{([^,]+),',bib))
    assert cited<=keys and len(cited)==12,(cited-keys,len(cited))
    for relative in re.findall(r'\\(?:input|includegraphics)(?:\[[^]]*\])?\{([^}]+)\}',tex):
        assert (BASE/relative).is_file(),relative
    pdf=pymupdf.open(BASE/'main.pdf')
    text='\n'.join(page.get_text() for page in pdf)
    assert '[?]' not in text and '??' not in text
    assert not pdf.metadata.get('author')
    for mode,row in summary['retrieval'].items():
        assert f"{row['pipeline_median_ms']:.2f}" in text,mode
        assert f"{row['pipeline_p95_ms']:.2f}" in text,mode
    fonts=sorted({font[3] for page in pdf for font in page.get_fonts()})
    assert any('TimesNewRoman' in f for f in fonts),fonts
    assert 8<=len(pdf)<=12,len(pdf)
    violations=[]
    for number,page in enumerate(pdf,1):
        for block in page.get_text('dict')['blocks']:
            if block['type']!=0:continue
            for line in block['lines']:
                x0,y0,x1,y1=line['bbox']
                if x0<20 or y0<20 or x1>page.rect.width-20 or y1>page.rect.height-20:
                    violations.append((number,line['bbox']))
    assert not violations,violations
    result=dict(status='passed',pages=len(pdf),citations=len(cited),fonts=fonts,
                source_hashes_checked=len(env['source_hashes']),raw_rows_checked=1625,
                all_metrics_recalculated_by='analyze_plot.py',pdf_margins_checked=True,
                limitations='Numerical and structural checks complement, not replace, visual inspection and author review.')
    (BASE/'results/artifact_validation.json').write_text(json.dumps(result,indent=2)+'\n')
    render=BASE/'build'/'rendered';render.mkdir(exist_ok=True)
    for i,page in enumerate(pdf):page.get_pixmap(matrix=pymupdf.Matrix(1.25,1.25)).save(render/f'page-{i+1}.png')
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
