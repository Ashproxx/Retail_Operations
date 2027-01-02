"""Verify pinned source ancestry, reviewed amendments and immutable branch archives."""
import argparse
import json
from pathlib import Path
import subprocess

def git(*args):return subprocess.check_output(['git',*args],text=True).strip()

def verify_sources(manifest):
    subprocess.run(['git','merge-base','--is-ancestor',manifest['base'],'HEAD'],check=True)
    amendments={}
    for amendment in manifest.get('amendments',[]):
        key=(amendment['source_sha'],amendment['path'])
        if key in amendments or not amendment.get('reason','').strip():
            raise SystemExit('FAIL: duplicate or undocumented source amendment')
        subprocess.run(['git','merge-base','--is-ancestor',amendment['commit'],'HEAD'],check=True)
        amendments[key]=amendment['commit']
    used=set()
    for source in manifest['sources']:
        subprocess.run(['git','merge-base','--is-ancestor',source['sha'],'HEAD'],check=True)
        paths=git('diff','--name-only',manifest['base'],source['sha']).splitlines()
        for path in paths:
            if path.startswith('app/') or (path.startswith('tests/') and not path.startswith('tests/foundation/')):
                key=(source['sha'],path)
                expected=amendments.get(key,source['sha'])
                if key in amendments:used.add(key)
                if not Path(path).is_file() or git('hash-object','--path',path,path)!=git('rev-parse',expected+':'+path):
                    raise SystemExit('FAIL: source implementation changed outside its pinned baseline: '+path)
        archive=Path('docs/integration/sources')/source['branch']
        for path in ['BRANCH_README.md','BRANCH_DELIVERABLES.md','docs/knowledge_graph/BRANCH_KNOWLEDGE_GRAPH.md','docs/knowledge_graph/BRANCH_KNOWLEDGE_GRAPH.json']:
            if not (archive/path).is_file() or git('hash-object','--path',str(archive/path),str(archive/path))!=git('rev-parse',source['sha']+':'+path):
                raise SystemExit('FAIL: branch record archive differs: '+str(archive/path))
    if used!=set(amendments):
        raise SystemExit('FAIL: amendment does not match a protected source path')
    return len(amendments)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--ci',action='store_true');args=parser.parse_args()
    branch=git('branch','--show-current')
    # SHARED DELTA (M15): recognize the seven isolated AIML extension branches.
    ml_branches={'codex/live-seasonal-dataset','docs/ml-methodology','platform/ml-core','platform/realtime-data','ml/forecasting-models','ml/auxiliary-models','ui/ml-dashboard','integration/ml-realtime-candidate'}
    integration_branches = {
        'phase-1', 'phase-2', 'phase-3', 'phase-4', 'phase-5', 'phase-6', 'phase-7', 'improvements', 'omer', 'codex/black-silver-ui',
        'integration/release-candidate', 'integration/conversational-retailops', 'integration/dual-model-retailops',
    }
    if branch not in ml_branches | integration_branches and not (args.ci and branch==''):
        raise SystemExit('FAIL: run on the approved integration candidate only')
    manifest=json.loads(Path('docs/integration/APPROVED_SOURCES.json').read_text())
    amendments=verify_sources(manifest)
    print(f'PASS: {len(manifest["sources"])} approved source baselines, {amendments} pinned reviewed amendments, ancestry and unchanged branch archives verified.')

if __name__=='__main__':main()
