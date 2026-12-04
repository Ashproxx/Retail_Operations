"""Package only research deliverables and an allowlisted reproducible source copy."""
from pathlib import Path
import hashlib
import json
import zipfile

BASE=Path(__file__).resolve().parents[1]
ROOT=BASE.parent

def main():
    assert (BASE/'main.pdf').is_file()
    destination=ROOT/'Retail_Retrieval_ICCIDC2026.zip'
    files=[p for p in BASE.rglob('*') if p.is_file() and p.name!='deliverable_hashes.json' and not any(x in p.relative_to(BASE).parts for x in ['build','__pycache__'])
           and p.suffix not in ['.aux','.log','.out','.blg','.synctex','.gz','.xdv']]
    sources=[]
    for folder in ['app','tests','evaluation']:
        sources.extend(p for p in (ROOT/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts
                       and p.suffix in ['.py','.json','.txt','.html','.css','.js'])
    sources += [ROOT/p for p in ['pyproject.toml','requirements.txt','requirements-dev.txt','scripts/download_evaluation_model.py']]
    manifest={str(p.relative_to(BASE)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    (BASE/'results/deliverable_hashes.json').write_text(json.dumps(manifest,indent=2)+'\n')
    files=[p for p in files if p.name!='deliverable_hashes.json']+[BASE/'results/deliverable_hashes.json']
    with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as archive:
        for p in files:archive.write(p,'paper_iccidc2026/'+p.relative_to(BASE).as_posix())
        for p in sources:archive.write(p,'paper_iccidc2026/source_snapshot/'+p.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(destination) as archive:
        assert archive.testzip() is None
        assert not any('/.env' in n or '/secrets/' in n or '/.retailops/' in n for n in archive.namelist())
    print(str(destination),destination.stat().st_size,'bytes')

if __name__=='__main__':main()
