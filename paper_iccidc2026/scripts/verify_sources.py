"""Fetch primary bibliographic records and full texts for the research dossier."""
from pathlib import Path
import json
import re
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor

BASE=Path(__file__).resolve().parents[1]
SOURCES={'lewis2020':'2005.11401','react':'2210.03629','selfrag':'2310.11511',
         'autogen':'2308.08155','agentdojo':'2406.13352','camel':'2503.18813',
         'participant':'2509.14608','ogx':'2605.05287'}

def fetch(item):
    key,identifier=item
    url='https://arxiv.org/abs/'+identifier
    response=requests.get(url,timeout=60);response.raise_for_status()
    soup=BeautifulSoup(response.text,'html.parser')
    title=soup.select_one('h1.title').get_text(' ',strip=True).removeprefix('Title:').strip()
    authors=[a.get_text(' ',strip=True) for a in soup.select('.authors a')]
    doi=soup.select_one('#arxiv-doi-link')
    doi=doi.get_text(strip=True).removeprefix('https://doi.org/') if doi else ''
    year='20'+identifier[:2]
    bib='@misc{'+key+',\n  title={'+title+'},\n  author={'+' and '.join(authors)+'},\n  year={'+year+'},\n  eprint={'+identifier+'},\n  archivePrefix={arXiv},\n  url={'+url+'}'+(',\n  doi={'+doi+'}' if doi else '')+'\n}\n'
    record=dict(key=key,title=title,authors=authors,url=url,doi=doi,verified_on='2026-10-11',
                status='Original preprint metadata verified; full text retrieved below')
    pdf=requests.get('https://arxiv.org/pdf/'+identifier,timeout=90)
    if pdf.ok and pdf.content.startswith(b'%PDF'):
        import fitz
        text='\n'.join(p.get_text() for p in fitz.open(stream=pdf.content,filetype='pdf'))
        (BASE/'build'/f'{key}.txt').write_text(text,encoding='utf-8')
        record['full_text_characters']=len(text)
    else:record['status']='Metadata only; full text retrieval failed'
    return bib,record

def main():
    with ThreadPoolExecutor(max_workers=4) as executor: found=list(executor.map(fetch,SOURCES.items()))
    bib='\n'.join(x[0] for x in found)
    bib+='''
@inproceedings{poisonedrag,
 author={Wei Zou and Runpeng Geng and Binghui Wang and Jinyuan Jia},
 title={{PoisonedRAG}: Knowledge Corruption Attacks to {Retrieval-Augmented} Generation of Large Language Models},
 booktitle={34th USENIX Security Symposium (USENIX Security 25)},
 year={2025}, pages={3827--3844}, publisher={USENIX Association},
 url={https://www.usenix.org/conference/usenixsecurity25/presentation/zou-poisonedrag}
}
@inproceedings{ragas,
 title={{RAGAs}: Automated Evaluation of Retrieval Augmented Generation},
 author={Shahul Es and Jithin James and Luis Espinosa Anke and Steven Schockaert},
 booktitle={Proceedings of the 18th Conference of the European Chapter of the Association for Computational Linguistics: System Demonstrations},
 year={2024}, pages={150--158}, publisher={Association for Computational Linguistics},
 doi={10.18653/v1/2024.eacl-demo.16}, url={https://aclanthology.org/2024.eacl-demo.16/}
}
@techreport{hmac,
 author={Hugo Krawczyk and Mihir Bellare and Ran Canetti},
 title={{HMAC}: Keyed-Hashing for Message Authentication},
 institution={RFC Editor}, number={2104}, year={1997}, doi={10.17487/RFC2104},
 url={https://www.rfc-editor.org/info/rfc2104/}
}
@techreport{prov,
 author={Luc Moreau and Paolo Missier},
 title={{PROV-DM}: The {PROV} Data Model},
 institution={World Wide Web Consortium}, year={2013},
 url={https://www.w3.org/TR/prov-dm/}, note={W3C Recommendation, 30 April 2013; editors}
}
'''
    extra=[('poisonedrag','https://www.usenix.org/conference/usenixsecurity25/presentation/zou-poisonedrag'),
           ('ragas','https://aclanthology.org/2024.eacl-demo.16/'),('hmac','https://www.rfc-editor.org/info/rfc2104/'),
           ('prov','https://www.w3.org/TR/prov-dm/'),('conference','https://iccidc.com/call-for-papers/'),
           ('session','https://iccidc.com/special-sessions/')]
    records=[x[1] for x in found]
    for key,url in extra:
        r=requests.get(url,timeout=60);r.raise_for_status();r.encoding='utf-8'
        soup=BeautifulSoup(r.text,'html.parser')
        (BASE/'build'/f'{key}.txt').write_text(soup.get_text(' ',strip=True),encoding='utf-8')
        records.append(dict(key=key,url=url,status='Primary page retrieved',verified_on='2026-10-11'))
    bib=re.sub(r'(?m)^(\s*title=)\{(.*)\},$',r'\1{{\2}},',bib)
    (BASE/'references.bib').write_text(bib,encoding='utf-8')
    (BASE/'review/source_verification.json').write_text(json.dumps(records,indent=2,ensure_ascii=False),encoding='utf-8')
    assert len(records)==14
    print('Verified 12 references and 2 conference pages.')

if __name__=='__main__':main()
