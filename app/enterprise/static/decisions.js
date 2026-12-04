 'use strict';
window.replenishmentActions=(()=>{
 let stop=()=>{},offer=()=>{},refresh=()=>{};
 const el=(t,text)=>{const n=document.createElement(t);if(text!=null)n.textContent=text;return n;};
 async function start(api,model){stop();if(model!=='retail')return;let stopped=false,epoch=0,proposalEpoch=0,canReview=false,policy=null,offset=0,snapshot=null;
  const pageSize=25,hashId=()=>{try{return location.hash.startsWith('#decision-')?decodeURIComponent(location.hash.slice(10)):null;}catch{return null;}};
  let focused=hashId();
  const root=el('section');root.className='answer';root.id='replenishment-decisions';
  const title=el('h2','Replenishment decisions'),status=el('p'),reload=el('button','Refresh decisions'),proposal=el('div'),list=el('div'),pager=el('nav'),previous=el('button','Previous decisions'),next=el('button','Next decisions'),back=el('button','Back to decisions');
  status.role='status';pager.className='decision-pager';pager.setAttribute('aria-label','Decision pages');pager.append(previous,next,back);
  root.append(title,el('p','A saved approval records a decision. It does not order goods or change stock.'),status,reload,proposal,list,pager);document.getElementById('retail-decisions').append(root);
  const hashChanged=()=>{focused=hashId();offset=0;snapshot=null;load();};window.addEventListener('hashchange',hashChanged);
  stop=()=>{stopped=true;epoch++;proposalEpoch++;window.removeEventListener('hashchange',hashChanged);root.remove();offer=()=>{};refresh=()=>{};};
  const field=(form,name,type='text',value='')=>{const label=el('label',name),input=el('input');input.type=type;input.value=value;input.required=true;label.append(input);form.append(label);return input;};
  async function load(){const current=++epoch,selected=focused,pageOffset=offset;status.textContent='Loading decisions…';list.replaceChildren();canReview=false;previous.disabled=true;next.disabled=true;back.hidden=!selected;previous.hidden=next.hidden=!!selected;
   try{const response=await api(selected?'demo/actions/'+encodeURIComponent(selected):'demo/actions?offset='+pageOffset+'&limit='+pageSize+(snapshot===null?'':'&snapshot='+snapshot));if(stopped||current!==epoch)return;
    const data=selected?{configured:true,can_review:response.can_review,rows:[response.row],total:1}:response;
    canReview=data.can_review;
    if(!canReview){proposalEpoch++;proposal.replaceChildren();policy=null;}
    if(!selected){snapshot=data.snapshot??null;previous.disabled=pageOffset===0;next.disabled=pageOffset+data.rows.length>=data.total;}
    status.textContent=data.configured?(selected?'Linked decision · current revision '+data.rows[0].revision:data.total?'Decisions '+(pageOffset+1)+'–'+(pageOffset+data.rows.length)+' of '+data.total+'. Refresh decisions to include new proposals.':'No decisions saved yet.'):'Decision storage has not been initialized.';
    for(const row of data.rows){
     const article=el('article');article.id='decision-'+row.id;
     article.append(el('h3',row.store_id+' / '+row.sku_id+' · '+row.status),el('p','Proposed '+row.evidence.suggested_units+' units · approved '+(row.approved_units??'not reviewed')+' · revision '+row.revision),el('p','Owner: '+(row.owner??'unassigned')+' · '+row.actor+' · '+row.at));
     if(!selected){const link=el('a','Open decision');link.href='#decision-'+encodeURIComponent(row.id);article.append(link);}
     if(row.outcome)article.append(el('p','Observed '+row.outcome.observed_at+' · source '+row.outcome.source+' · window closes '+row.outcome.window_end),el('p','Outcome: '+row.outcome.status+' · received '+(row.outcome.received_units??'unknown')+' · remaining '+(row.outcome.remaining_units??'unknown')+' · '+row.outcome.reason));
     const evidence=el('details');evidence.append(el('summary','Saved evidence and history'),el('pre',JSON.stringify(row.evidence,null,2)));
     const history=el('button','Load decision history'),historyText=el('pre'),historyStatus=el('p'),historyPager=el('nav'),historyPrevious=el('button','Previous revisions'),historyNext=el('button','Next revisions');
     historyStatus.role='status';historyPager.className='decision-pager';historyPager.setAttribute('aria-label','Decision revision pages');historyPager.hidden=true;historyPager.append(historyPrevious,historyNext);evidence.append(history,historyStatus,historyText,historyPager);
     let historyOffset=0,historyEpoch=0;
     async function loadHistory(){const ticket=++historyEpoch,start=historyOffset;history.disabled=true;historyPrevious.disabled=historyNext.disabled=true;historyText.textContent='';historyStatus.textContent='Loading revisions…';
      try{const h=await api('demo/actions/'+encodeURIComponent(row.id)+'/history?offset='+start+'&limit='+pageSize);if(stopped||current!==epoch||ticket!==historyEpoch)return;historyText.textContent=JSON.stringify(h.rows,null,2);historyStatus.textContent=h.total?'Revisions '+(start+1)+'–'+(start+h.rows.length)+' of '+h.total:'No revisions available.';historyPager.hidden=false;historyPrevious.disabled=start===0;historyNext.disabled=start+h.rows.length>=h.total;}
      catch(e){if(!stopped&&current===epoch&&ticket===historyEpoch)historyStatus.textContent=e.message;}
      finally{if(!stopped&&current===epoch&&ticket===historyEpoch)history.disabled=false;}
     }
     history.onclick=()=>{historyOffset=0;return loadHistory();};historyPrevious.onclick=()=>{historyOffset=Math.max(0,historyOffset-pageSize);return loadHistory();};historyNext.onclick=()=>{historyOffset+=pageSize;return loadHistory();};article.append(evidence);
     if(canReview&&row.status!=='rejected'){
      const form=el('form'),cmdLabel=el('label','Action'),command=el('select');
      const choices=row.status==='proposed'?['approve','reject']:row.status==='approved'?['assign','complete','link_delivery']:['link_delivery','evaluate'];
      choices.forEach(c=>{const option=el('option',c.replaceAll('_',' '));option.value=c;command.append(option);});cmdLabel.append(command);form.append(cmdLabel);
      const reason=field(form,'Reason'),units=field(form,'Approved units','number',String(row.approved_units??row.evidence.suggested_units));units.min=0;units.max=100000;units.step=1;
      const ownerLabel=el('label','Authorized owner'),owner=el('select');owner.append(el('option','Choose owner'));owner.firstChild.value='';ownerLabel.append(owner);form.append(ownerLabel);
      api('demo/owners?store='+encodeURIComponent(row.store_id)).then(d=>{if(stopped||current!==epoch)return;d.owners.forEach(id=>{const o=el('option',id);o.value=id;owner.append(o);});owner.value=row.owner||'';}).catch(()=>{});
      const delivery=field(form,'Linked delivery event ID');delivery.required=false;
      const save=el('button','Record decision'),message=el('p');message.role='status';form.append(save,message);let operation=crypto.randomUUID();
      const adjust=()=>{units.parentNode.hidden=command.value!=='approve';units.required=command.value==='approve';ownerLabel.hidden=!['approve','assign'].includes(command.value);owner.required=command.value==='assign';delivery.parentNode.hidden=command.value!=='link_delivery';delivery.required=command.value==='link_delivery';};command.onchange=adjust;adjust();
      form.oninput=()=>{operation=crypto.randomUUID();};
      form.onsubmit=async e=>{e.preventDefault();save.disabled=true;const body={command:command.value,id:row.id,expected_revision:row.revision,operation_id:operation,reason:reason.value.trim()};if(command.value==='approve')body.approved_units=Number(units.value);if(['approve','assign'].includes(command.value)&&owner.value)body.owner=owner.value;if(command.value==='link_delivery')body.delivery_id=delivery.value.trim();
       try{await api('demo/actions',body);if(!stopped&&current===epoch)await load();}catch(err){if(!stopped&&current===epoch){message.textContent=err.message+(err.status===409?' Refresh decisions before reviewing again.':'');save.disabled=err.status===409;}}};article.append(form);
     }
     list.append(article);
     if(selected){article.tabIndex=-1;article.scrollIntoView({block:'start'});article.focus({preventScroll:true});}
    }
   }catch(e){if(!stopped&&current===epoch)status.textContent=e.message;}
  }
  offer=body=>{if(stopped)return;if(!canReview){status.textContent='Only an authorized retail manager can save a decision.';return;}const draft=++proposalEpoch;policy={...body};proposal.replaceChildren();const p=el('p','Save a fresh server-computed recommendation for '+policy.store_id+' / '+policy.sku_id),form=el('form'),reason=field(form,'Proposal reason'),save=el('button','Save recommendation'),message=el('p');form.append(save,message);proposal.append(p,form);let operation=crypto.randomUUID();form.oninput=()=>{operation=crypto.randomUUID();};const captured={...policy};form.onsubmit=async e=>{e.preventDefault();save.disabled=true;const origin=epoch;try{await api('demo/actions',{command:'propose',policy:captured,operation_id:operation,reason:reason.value.trim(),expected_revision:0});if(stopped||draft!==proposalEpoch)return;proposal.replaceChildren();if(origin===epoch){focused=null;offset=0;snapshot=null;window.history.replaceState(null,'','#replenishment-decisions');await load();}else{status.textContent='Recommendation saved. Refresh decisions to include new proposals.';}}catch(err){if(!stopped&&draft===proposalEpoch){message.textContent=err.message;save.disabled=false;}}};proposal.scrollIntoView({block:'nearest'});reason.focus();};
  previous.onclick=()=>{offset=Math.max(0,offset-pageSize);return load();};next.onclick=()=>{offset+=pageSize;return load();};
  back.onclick=()=>{focused=null;offset=0;snapshot=null;window.history.replaceState(null,'','#replenishment-decisions');return load();};
  refresh=()=>{offset=0;snapshot=null;return load();};reload.onclick=refresh;await load();
 }
 return {start,stop:()=>stop(),offer:body=>offer(body),refresh:()=>refresh()};
})();
