from pathlib import Path
import json
import pymupdf as pdf
import unicodedata
import html

src=Path(__file__).with_name("prompt.json")
pages=json.loads(src.read_text(encoding="utf-8"))
doc=pdf.open()
out=Path.cwd()/"output"/"RetailOps_Next_Milestone_Codex_Master_Prompt.pdf"
out.parent.mkdir(exist_ok=True)
for idx,(title,summary,blocks) in enumerate(pages,1):
    pg=doc.new_page(width=595,height=842)
    pg.draw_rect(pdf.Rect(0,0,595,12),fill=(.035,.34,.33),color=None)
    pg.insert_text((46,51),"RETAIL OPERATIONS   /   CODEX MASTER PROMPT",fontsize=9,fontname="hebo",color=(.04,.35,.34))
    pg.insert_text((420,51),"24 NOVEMBER 2026",fontsize=9,fontname="helv",color=(.22,.28,.31))
    body="<h1>"+html.escape(title)+"</h1><div class='intro'>"+html.escape(summary)+"</div>"
    for heading,paragraph in blocks:
        body+="<h2>"+html.escape(heading)+"</h2><p>"+html.escape(paragraph)+"</p>"
    css="""*{font-family:sans-serif;}body{margin:0;color:#1e2930;}h1{font-size:27pt;line-height:1.08;margin:0 0 13pt;color:#13332e;}div.intro{font-size:13pt;line-height:1.31;color:#244943;margin-bottom:19pt;}h2{font-size:13.4pt;color:#104b45;margin:14pt 0 4pt;}p{font-size:11.4pt;line-height:1.35;margin:0 0 10pt;}"""
    spare,scale=pg.insert_htmlbox(pdf.Rect(45,79,548,774),body,css=css,scale_low=.90)
    assert spare>=0,(idx,spare)
    pg.draw_line((46,789),(549,789),color=(.65,.74,.71),width=.65)
    pg.insert_text((46,811),"Ashwin Kumaar   /   Retail_Operations",fontsize=9,color=(.22,.28,.31))
    pg.insert_text((504,811),f"{idx} of 4",fontsize=9,color=(.22,.28,.31))
doc.set_metadata({"title":"RetailOps | Next milestone Codex master prompt","author":"Ashwin Kumaar | RetailOps project"})
doc.save(out,deflate=True);doc.close()
with pdf.open(out) as check:
    assert len(check)==4
    for page,(title,summary,blocks) in zip(check,pages):
        extracted=" ".join(page.get_text().split()).replace("\u00ad","")
        extracted=unicodedata.normalize('NFKC',extracted)
        assert title in extracted and all(h in extracted for h,b in blocks)
        assert " ".join(blocks[-1][1].split()[-4:]) in extracted,extracted[-300:]
        assert all(0<=r[0]<r[2]<=596 and 0<=r[1]<r[3]<=843 for r in page.get_text("blocks"))
    check[0].get_pixmap(matrix=pdf.Matrix(.85,.85)).save(src.with_name("layout.png"))
print(out)

