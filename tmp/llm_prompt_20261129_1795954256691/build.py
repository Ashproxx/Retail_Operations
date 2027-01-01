from pathlib import Path
import html
import json
import re
import unicodedata
import pymupdf as pdf

data=Path(__file__).with_name('content.json')
pages=json.loads(data.read_text(encoding='utf8'))
links=[
 ('LLM tutorial (GeeksforGeeks)','https://www.geeksforgeeks.org/deep-learning/large-language-model-llm-tutorial/'),
 ('Qwen model card','https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct'),
 ('PEFT: LoRA','https://huggingface.co/docs/peft/en/developer_guides/lora'),
 ('TRL: supervised fine-tuning','https://huggingface.co/docs/trl/en/sft_trainer')]
doc=pdf.open()
prompt=[]
for n,(title,sub,sections) in enumerate(pages,1):
    prompt.extend([title,''])
    pg=doc.new_page(width=595,height=842)
    pg.draw_rect(pg.rect,color=None,fill=(.961,.961,.949))
    pg.draw_line((39,48),(556,48),color=(.6,.64,.62),width=.6)
    pg.insert_text((39,37),'RETAILOPS   /   CODEX MASTER PROMPT',fontsize=9,fontname='hebo',color=(.12,.18,.17))
    pg.insert_text((451,37),'29 NOVEMBER 2026',fontsize=8.5,color=(.15,.18,.17))
    pg.insert_text((40,75),f'{str(n).zfill(2)}     {sub.upper()}',fontsize=9,fontname='hebo',color=(.17,.32,.30))
    body='<h1>'+html.escape(title)+'</h1>'
    for h,t in sections:
        body+='<h2>'+html.escape(h)+'</h2><p>'+html.escape(t)+'</p>'
        prompt.extend([h,t,''])
    if n==len(pages):
        body+='<div class="refs">'+ ' &nbsp; / &nbsp; '.join('<a href="'+url+'">'+html.escape(label)+'</a>' for label,url in links)+'</div>'
    css="""*{font-family:sans-serif;color:#1d2625;}body{margin:0;}h1{font-family:serif;font-weight:normal;font-size:29pt;line-height:1.02;margin:1pt 0 16pt;color:#111a19;}h2{font-size:12.5pt;line-height:1.1;margin:12pt 0 3pt;color:#25413d;}p{font-size:10.7pt;line-height:1.30;margin:0 0 3pt;}div.refs{font-size:8.3pt;margin-top:8pt;}a{color:#285248;}"""
    spare,scale=pg.insert_htmlbox(pdf.Rect(39,89,556,788),body,css=css,scale_low=.86)
    assert spare>=0,(n,scale,spare)
    pg.draw_line((39,799),(556,799),color=(.6,.64,.62),width=.6)
    pg.insert_text((39,816),'Ashwin Kumaar   /   Retail Operations',fontsize=8.5,color=(.22,.29,.27))
    pg.insert_text((506,816),f'{n:02d}  /  {len(pages):02d}',fontsize=8.5,color=(.22,.29,.27))
    print(n,round(scale,3))
prompt.extend(label+'   '+url for label,url in links)
txt='RetailOps | Local LLM and website implementation prompt\n\n'+'\n'.join(prompt)+'\n'
doc.embfile_add('RetailOps_Codex_Prompt.txt',txt.encode('utf8'),filename='RetailOps_Codex_Prompt.txt',desc='Complete copyable master prompt')
doc.set_metadata({'title':'RetailOps | Independent Assistant and Daily Training','subject':'Codex master implementation prompt prepared for Ashwin Kumaar','keywords':'RetailOps, LLM, LoRA, incremental training, FastAPI'})
out=Path.cwd()/'output'/'RetailOps_Independent_LLM_Master_Prompt.pdf'
out.parent.mkdir(exist_ok=True)
doc.subset_fonts()
doc.save(out,garbage=4,deflate=True);doc.close()
def norm(s): return ''.join(unicodedata.normalize('NFKC',s).replace('\u00ad','').split())
with pdf.open(out) as check:
    assert len(check)==len(pages)
    for pg,(title,_,sections) in zip(check,pages):
        text=norm(pg.get_text())
        assert norm(title) in text
        for h,t in sections:
            assert norm(h) in text and norm(t[-40:]) in text,(pg.number,h)
    assert check.embfile_get(0).decode('utf8')==txt
    assert len(check[-1].get_links())>=4
    check[0].get_pixmap(matrix=pdf.Matrix(.72,.72)).save(data.with_name('preview.png'))
print(out)

