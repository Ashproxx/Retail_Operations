from PIL import Image, ImageOps, ImageDraw
from pathlib import Path
files=sorted(Path('tmp/pdfs').glob('prompt-*.png'))
canvas=Image.new('RGB',(1272,1800),'#ccd4dd')
for i,p in enumerate(files):
 im=Image.open(p).convert('RGB'); im.thumbnail((636,900)); canvas.paste(im,((i%2)*636,(i//2)*600))
canvas=Image.new('RGB',(1272,2700),'#ccd4dd')
for i,p in enumerate(files):
 im=Image.open(p).convert('RGB'); im.thumbnail((636,900)); canvas.paste(im,((i%2)*636,(i//2)*900))
canvas.save('tmp/pdfs/review.png')
