'use strict';
window.shopperWorkspace=(()=>{
  let epoch=0;
  const root=()=>document.getElementById('shopper-preview');
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  function stop(){epoch++;const host=root();if(host){host.replaceChildren();host.hidden=true;}}
  function start(api,workspace){
    stop();if(workspace!=='retail')return;
    const host=root();host.hidden=false;
    const details=node('details'),summary=node('summary','Shopper segments · supplied-file preview');details.append(summary);
    details.append(node('p','Management access required. Supply JSON with stable shopper IDs, dated purchases and linked refunds. This preview does not import operational records or create churn predictions. Downloaded reports contain private IDs; keep them local.'));
    const form=node('form'),label=node('label','Shopper history JSON'),file=node('input');
    file.type='file';file.accept='.json,application/json';file.required=true;label.append(file);
    const submit=node('button','Preview segments');submit.type='submit';form.append(label,submit);
    const status=node('p');status.role='status';const result=node('section');
    details.append(form,status,result);host.append(details);
    file.onchange=()=>{epoch++;result.replaceChildren();status.textContent='';submit.disabled=false;};
    form.onsubmit=async event=>{
      event.preventDefault();const ticket=++epoch;submit.disabled=true;result.replaceChildren();status.textContent='Reading supplied history…';
      try{
        const chosen=file.files[0];if(!chosen||chosen.size>10_000_000)throw new Error('Choose a JSON file of at most 10 MB.');
        const text=await chosen.text();if(ticket!==epoch)return;
        let body;try{body=JSON.parse(text,(_key,value)=>{
          if(typeof value==='number'&&!Number.isSafeInteger(value))throw new Error('Website numbers must be exact safe integers. Use the local CLI for larger values.');
          return value;
        });}catch(error){throw error instanceof SyntaxError?new Error('This file is not valid JSON.'):error;}
        if(body===null||typeof body!=='object'||Array.isArray(body))throw new Error('Supply a JSON object matching the shopper input schema.');
        const report=await api('retail/shopper-segments',body);if(ticket!==epoch)return;
        const data=report.payload;
        result.append(node('h3','Supplied shopper segments'),node('p','Declared source: '+data.source+' · Store: '+data.store_id+' · Currency: '+data.currency+' · Cutoff: '+data.cutoff));
        result.append(node('p',data.assignments.length+' supplied shoppers · Rule version '+data.rules.version+'. Input completeness and identity accuracy are not independently verified.'));
        const table=node('table'),head=node('thead'),row=node('tr'),rows=node('tbody');
        for(const title of ['Behavior group','Shoppers','Days since purchase (range)','Orders (range)','Net value (range, '+data.currency+' minor units)']){const th=node('th',title);th.scope='col';row.append(th);}head.append(row);table.append(head,rows);
        for(const [group,count] of Object.entries(data.segment_sizes)){
          const tr=node('tr');tr.append(node('td',group.replaceAll('_',' ')),node('td',String(count)));
          for(const field of ['recency_days','frequency_orders','net_monetary_minor']){
            const range=data.segment_characteristics?.[group]?.[field];
            tr.append(node('td',range==null?'Not recorded':range.join(' to ')));
          }
          rows.append(tr);
        }
        const wrap=node('div');wrap.className='table-wrap';wrap.append(table);result.append(wrap);
        if(!data.assignments.length)result.append(node('p','No supplied customers were known by this cutoff.'));
        const definitions=node('details');definitions.append(node('summary','Rules and limitations'));
        definitions.append(node('p','History window: '+data.history_start+' through '+data.cutoff+' (inclusive). Recent: at most '+data.rules.recent_days+' days since purchase. Repeat: at least '+data.rules.repeat_orders+' orders. High value: at least '+data.rules.high_value_minor+' '+data.currency+' minor units, net of linked refunds.'));
        data.definitions.forEach(text=>definitions.append(node('p',text)));result.append(definitions);
        const download=node('button','Download private snapshot JSON');download.type='button';
        download.onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));const link=node('a');link.href=url;link.download='retailops-shopper-snapshot.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};result.append(download);
        status.textContent='Preview ready. No operational records were changed.';
        if(window.shopperHistory){const save=node('button','Save this history');save.type='button';save.onclick=()=>{window.shopperHistory.offer(body);const panel=document.getElementById('shopper-history');const details=panel?.querySelector('details');if(details)details.open=true;panel?.scrollIntoView({block:'nearest'});};result.append(save);}
      }catch(error){if(ticket===epoch)status.textContent=error.message;}
      finally{if(ticket===epoch)submit.disabled=false;}
    };
  }
  return {start,stop};
})();
