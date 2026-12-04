from pathlib import Path
import textwrap

root = Path(__file__).resolve().parents[1]
source = root / 'output/RetailOps_Four_Module_Codex_Master_Prompt.md'
target = source.with_suffix('.pdf')
pages = []
commands = []
y = 780

def esc(s):
    return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')

def draw(s, x, yy, size=10.5, bold=False, color='0.16 0.20 0.26'):
    commands.append(f'BT /F{2 if bold else 1} {size} Tf {color} rg 1 0 0 1 {x} {yy} Tm ({esc(s)}) Tj ET')

def start():
    global commands, y
    commands = ['0.12 0.24 0.34 rg 0 812 595 30 re f']
    draw('RETAILOPS  /  CODEX IMPLEMENTATION BRIEF', 45, 823, 9, True, '1 1 1')
    y = 780

def finish():
    commands.append('0.75 0.80 0.84 RG 45 40 m 550 40 l S')
    draw('Ashwin Kumaar  |  04 Nov 2026  |  Current branch only', 45, 26, 8)
    draw(str(len(pages)+1), 540, 26, 8)
    pages.append('\n'.join(commands).encode('cp1252'))

start()
import re
content = re.sub(r'(?m)^(#+ [^\n]+)\n(?!\n)', r'\1\n\n', source.read_text(encoding='utf-8'))
for para in content.split('\n\n'):
    para = para.strip()
    if not para:
        continue
    heading = para.startswith('#')
    title = para.startswith('# ')
    s = para.lstrip('# ').replace('\n', ' ')
    size = 21 if title else 14 if heading else 10.5
    width = 41 if title else 60 if heading else 94
    lines = textwrap.wrap(s, width=width, break_long_words=False, break_on_hyphens=False)
    step = 27 if title else 19 if heading else 14.5
    need = len(lines)*step + (42 if heading else 10)
    if y - need < 60:
        finish(); start()
    for line in lines:
        if y < 65:
            finish(); start()
        draw(line, 45, y, size, heading)
        y -= step
    y -= 12 if heading else 9
finish()

objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>']
kids=[]
for stream in pages:
    page_id=len(objects)+1
    kids.append(f'{page_id} 0 R')
    objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {page_id+1} 0 R >>'.encode())
    objects.append(f'<< /Length {len(stream)} >>\nstream\n'.encode()+stream+b'\nendstream')
objects[1]=f'<< /Type /Pages /Count {len(pages)} /Kids [{" ".join(kids)}] >>'.encode()
pdf=bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n'); offsets=[0]
for i,obj in enumerate(objects,1):
    offsets.append(len(pdf)); pdf.extend(f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n')
xref=len(pdf)
pdf.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
for offset in offsets[1:]:
    pdf.extend(f'{offset:010d} 00000 n \n'.encode())
pdf.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
target.write_bytes(pdf)
assert b'no new branch' in pdf
assert all(pdf[o:].startswith(f'{i} 0 obj'.encode()) for i,o in enumerate(offsets) if i)
print(f'Created {target}; {len(pages)} pages; {len(pdf)} bytes; PDF structure validated')
