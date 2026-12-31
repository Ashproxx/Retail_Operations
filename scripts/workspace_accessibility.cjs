/* Browser checks for the public entry, before any credentials are filled. */
const assert=require('node:assert/strict');
const path=require('node:path');

async function audit(page,name) {
  await page.evaluate(require('axe-core').source);
  const issues=await page.evaluate(async()=>{
    const result=await window.axe.run(document,{
      runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}
    });
    return result.violations.map(v=>[v.id,v.nodes.slice(0,3).map(n=>n.target)]);
  });
  assert.deepEqual(issues,[],name+' accessibility violations '+JSON.stringify(issues));
}

async function checkEntry(page,name,output) {
  await page.locator('.entry input:visible').first().waitFor();
  await page.evaluate(async()=>{document.activeElement.blur();await document.fonts.ready;});
  for (const width of [1440,1280,768,390,320]) {
    await page.setViewportSize({width,height:width===1440?900:width===1280?720:844});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    if (width===1440 || width===390) await audit(page,name+' '+width);
    if (width!==768) await page.screenshot({path:path.join(output,name+'-'+width+'.png'),fullPage:true});
  }
  await page.getByRole('link',{name:'Skip to account access',exact:true}).press('Enter');
  assert.equal(await page.evaluate(()=>document.activeElement.id),'access');
  await page.setViewportSize({width:1440,height:1000});
}

module.exports={audit,checkEntry};
