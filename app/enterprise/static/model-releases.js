'use strict';
window.modelReleases=(()=>{
 let stop=()=>{},offer=()=>{};
 const el=(tag,text)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;return node;};
 async function start(api,model){
  stop();if(model!=='retail')return;
  let stopped=false,epoch=0,draftEpoch=0,offset=0,canManage=false,configured=false;
  const root=el('details');root.className='answer';root.id='model-releases';
  const status=el('p'),refresh=el('button','Refresh versions'),draft=el('div'),list=el('div'),pages=el('div');
  status.role='status';refresh.type='button';pages.className='choices';
  root.append(el('summary','Forecast versions'),el('p','Review simulated forecast evidence before switching a replenishment model. Approvals and rollback require an administrator. No model is activated automatically.'),status,refresh,draft,list,pages);
  document.getElementById('forecast-releases').append(root);
  stop=()=>{stopped=true;epoch++;draftEpoch++;root.remove();offer=()=>{};};
  const reasonField=form=>{const label=el('label','Review reason'),input=el('input');input.required=true;input.maxLength=1000;label.append(input);form.append(label);return input;};
  async function load(page=offset){
   const current=++epoch;offset=page;refresh.disabled=true;list.replaceChildren();pages.replaceChildren();status.textContent='Loading forecast versions…';
   try{
    const data=await api('demo/models?offset='+offset+'&limit=25');if(stopped||current!==epoch)return;
    canManage=data.can_manage;configured=data.configured;
    status.textContent=!configured?'Model release storage is not configured.':data.total?'Showing '+(offset+1)+'–'+(offset+data.rows.length)+' of '+data.total+' versions.':'No saved versions. Replenishment uses the baseline fallback.';
    for(const row of data.rows){
     const article=el('article'),forecast=row.artifact.forecast,metrics=forecast.validation.holdout?.metrics;
     article.append(el('h3',row.store_id+' / '+row.sku_id+' · '+row.horizon+' days · '+row.status),el('p',forecast.model+' · SIMULATED · cutoff '+forecast.cutoff+' · revision '+row.revision));
     article.append(el('p',metrics?'Saved evaluation MAE '+metrics.mae+' · WAPE '+(metrics.wape??'unavailable'):'Horizon evaluation unavailable. This version cannot pass review yet.'));
     if(row.evaluation)article.append(el('p',row.evaluation.passed?'Evidence completeness checks passed; this does not prove real-world accuracy.':'Evidence checks failed. Review missing or changed evidence before capturing another version.'));
     const evidence=el('details'),history=el('button','Load version history'),historyText=el('pre');history.type='button';
     evidence.append(el('summary','Evaluation and provenance'),el('pre',JSON.stringify({id:row.id,artifact_sha256:row.artifact_sha256,evaluation:row.evaluation,artifact:row.artifact},null,2)),history,historyText);article.append(evidence);
     history.onclick=async()=>{history.disabled=true;try{const result=await api('demo/models/'+row.id+'/history');if(!stopped&&current===epoch)historyText.textContent=JSON.stringify(result.rows,null,2);}catch(e){if(!stopped&&current===epoch)historyText.textContent=e.message;}finally{history.disabled=false;}};
     const commands={candidate:['evaluate'],evaluated:row.evaluation?.passed?['approve','reject']:['reject'],approved:['activate'],active:['fallback'],retired:row.last_activated_at?['rollback']:[],rejected:[]}[row.status]||[];
     if(canManage&&commands.length){
      const form=el('form'),label=el('label','Review action'),command=el('select');
      const names={evaluate:'Check evaluation',approve:'Approve candidate',reject:'Reject candidate',activate:'Activate approved version',fallback:'Return to baseline fallback',rollback:'Restore this retired version'};
      commands.forEach(value=>{const option=el('option',names[value]);option.value=value;command.append(option);});label.append(command);form.append(label);
      const reason=reasonField(form),save=el('button','Record model review'),message=el('p');message.role='status';form.append(save,message);let operation=crypto.randomUUID();form.oninput=()=>{operation=crypto.randomUUID();};
      form.onsubmit=async e=>{e.preventDefault();if(save.disabled)return;save.disabled=true;
       try{await api('demo/models',{command:command.value,candidate_id:row.id,expected_revision:row.revision,deployment_revision:row.deployment.revision,operation_id:operation,reason:reason.value.trim()});if(!stopped&&current===epoch)await load();}
       catch(err){if(!stopped&&current===epoch){message.textContent=err.message+(err.status===409?' Refresh versions before another review.':'');save.disabled=err.status===409;}}
      };article.append(form);
     }
     list.append(article);
    }
    const previous=el('button','Previous versions'),next=el('button','Next versions');previous.type=next.type='button';previous.disabled=offset===0;next.disabled=offset+25>=data.total;
    previous.onclick=()=>load(Math.max(0,offset-25));next.onclick=()=>load(offset+25);pages.append(previous,next);
   }catch(err){if(!stopped&&current===epoch)status.textContent=err.message;}
   finally{if(!stopped&&current===epoch)refresh.disabled=false;}
  }
  offer=policy=>{
   if(stopped)return;root.open=true;
   if(!configured||!canManage){status.textContent=!configured?'Initialize model release storage before saving a version.':'Only an administrator can save a model candidate.';return;}
   const current=++draftEpoch,captured={...policy},form=el('form'),reason=reasonField(form),save=el('button','Save candidate'),message=el('p');message.role='status';
   form.append(save,message);draft.replaceChildren(el('p','Save a fresh, server-computed evaluation for '+policy.store_id+' / '+policy.sku_id+'. Activation requires separate review.'),form);
   let operation=crypto.randomUUID();form.oninput=()=>{operation=crypto.randomUUID();};
   form.onsubmit=async e=>{e.preventDefault();if(save.disabled)return;save.disabled=true;
    try{await api('demo/models',{command:'capture',policy:captured,reason:reason.value.trim(),operation_id:operation,expected_revision:0});if(!stopped&&current===draftEpoch){draft.replaceChildren();await load(0);}}
    catch(err){if(!stopped&&current===draftEpoch){message.textContent=err.message;save.disabled=false;}}
   };draft.scrollIntoView({block:'nearest'});reason.focus();
  };
  refresh.onclick=()=>load();await load();
 }
 return {start,stop:()=>stop(),offer:policy=>offer(policy)};
})();
