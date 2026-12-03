'use strict';
window.shopperHistory=(()=>{
  let epoch=0, api=null, draftVersion=0, importHost=null, status=null, refreshAll=null;
  const root=()=>document.getElementById('shopper-history');
  const n=(tag,text)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;return el;};
  const button=(text,fn)=>{const el=n('button',text);el.type='button';el.onclick=fn;return el;};
  const field=(form,text,type='text',value='')=>{const label=n('label',text),input=n('input');input.type=type;input.value=value;label.append(input);form.append(label);return input;};
  const download=data=>{const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'})),a=n('a');a.href=url;a.download='retailops-private-shopper-history.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
  function stop(){epoch++;draftVersion++;api=null;importHost=null;refreshAll=null;const host=root();if(host){host.replaceChildren();host.hidden=true;}}
  // Exact retries keep their operation ID. Editing content creates a new operation.
  function sender(command){let last='',id='';return body=>{const key=JSON.stringify(body);if(key!==last){last=key;id=crypto.randomUUID();}return api('retail/shoppers/'+command,{...body,operation_id:id});};}
  function pager(host,page,load){const nav=n('div');nav.className='shopper-pager';const back=button('Previous',()=>load(Math.max(0,page.offset-25))),next=button('Next',()=>load(page.offset+25));back.disabled=page.offset===0;next.disabled=page.offset+page.rows.length>=page.total;nav.append(back,n('span',page.total?`${page.offset+1}–${page.offset+page.rows.length} of ${page.total}`:'0 records'),next);host.append(nav);}
  function mutation(form,submit,path,makeBody,done,valid=()=>true){
    const send=sender(path);let busy=false,conflict=false;
    form.onsubmit=async event=>{event.preventDefault();if(busy||!api||!valid())return;const ticket=epoch;busy=true;submit.disabled=true;status.textContent='Saving…';
      try{const result=await send(makeBody());if(ticket!==epoch||!valid())return;status.textContent='Saved. Earlier evidence remains available.';done(result);}
      catch(error){if(ticket===epoch&&valid()){status.textContent=error.message;if(error.status===409){conflict=true;submit.disabled=true;status.textContent+=' Reload this form from its snapshot or file before retrying.';return;}}}
      finally{busy=false;if(ticket===epoch&&valid()&&!conflict)submit.disabled=false;}
    };
  }
  function offer(body){
    if(!api||!importHost)return;
    const version=++draftVersion,ticket=epoch;importHost.replaceChildren();
    importHost.append(n('h3','Save supplied history'),n('p',`${body.store_id} · ${body.currency} · ${body.source}. Existing IDs must match their saved content. This stores private identifiers locally.`));
    const form=n('form'),reason=field(form,'Import reason'),from=field(form,'Complete purchase/refund coverage from (optional)','date'),through=field(form,'Complete coverage through (optional)','date');reason.required=true;reason.maxLength=1000;
    form.append(n('p','Leave both dates blank unless you can attest that this entire scope has complete purchase and refund coverage. This declaration is not independently verified.'));
    const save=n('button','Save history and snapshot');save.type='submit';save.disabled=true;form.append(save);importHost.append(form);
    // Scope lists are paginated; resolve the exact scope without guessing its current revision.
    (async()=>{let offset=0,found=null;try{while(true){const page=await api('retail/shoppers/scopes?offset='+offset+'&limit=100');if(ticket!==epoch||version!==draftVersion)return;
      if(!page.configured)throw new Error('Shopper storage needs local initialization before saving.');
      found=page.rows.find(s=>s.store_id===body.store_id&&s.currency===body.currency&&s.source===body.source);if(found||offset+page.rows.length>=page.total)break;offset+=100;}
      save.disabled=false;
      mutation(form,save,'import',()=>({history:body,expected_revision:found?.revision||0,reason:reason.value,complete_from:from.value||null,complete_through:through.value||null}),()=>{importHost.replaceChildren();draftVersion++;refreshAll();},()=>version===draftVersion);
    }catch(error){if(ticket===epoch&&version===draftVersion)status.textContent=error.message;}})();
  }
  function start(client,workspace){
    stop();if(workspace!=='retail')return;api=client;const host=root();host.hidden=false;
    const details=n('details');details.append(n('summary','Saved shopper history and reviews'),n('p','Stable, supplied shopper identities only. Anonymous simulated sales are not assigned invented customers. All sources stay separate by store and currency.'));
    status=n('p');status.role='status';importHost=n('div');const listHost=n('div'),detailHost=n('div'),actionHost=n('div');
    details.append(status,importHost,listHost,detailHost,actionHost);host.append(details);
    let listRequest=0,detailRequest=0,actionRequest=0;
    const valid=(ticket,kind,request)=>ticket===epoch&&request===({list:listRequest,detail:detailRequest,action:actionRequest}[kind]);
    const loadSnapshots=async(offset=0)=>{
      const ticket=epoch,request=++listRequest;listHost.replaceChildren(n('p','Loading saved snapshots…'));
      try{const page=await api('retail/shoppers/snapshots?offset='+offset);if(!valid(ticket,'list',request))return;listHost.replaceChildren(n('h3','Dated snapshots'));
        if(!page.configured){listHost.append(n('p','Initialize local shopper storage to enable saving. Supplied-file preview remains available.'));return;}
        if(!page.total)listHost.append(n('p','No history saved. Preview a supplied JSON file above, then choose Save this history. No customer records are generated automatically.'));
        page.rows.forEach(s=>{const article=n('article');article.append(n('h4',`${s.store_id} · ${s.cutoff}`),n('p',`${s.source} · ${s.currency} · ${s.shoppers} shoppers · import revision ${s.revision}`),button('Open snapshot',()=>openSnapshot(s.id,0)));listHost.append(article);});pager(listHost,page,loadSnapshots);
      }catch(error){if(valid(ticket,'list',request))listHost.replaceChildren(n('p',error.message));}
    };
    const openSnapshot=async(id,offset=0)=>{
      const ticket=epoch,request=++detailRequest;detailHost.replaceChildren(n('p','Loading authorized shopper detail…'));
      try{const saved=await api('retail/shoppers/snapshots/'+encodeURIComponent(id)+'?offset='+offset);if(!valid(ticket,'detail',request))return;
        const report=saved.report;detailHost.replaceChildren(n('h3','Snapshot · '+report.cutoff),n('p',`${report.store_id} · ${report.currency} · ${report.source}`),n('p',saved.availability_note));
        if(report.changes_summary)detailHost.append(n('p',`${report.changes_summary.transitions} behavior-group changes since the prior comparable snapshot. Changes may reflect late data; they are not retention effects.`));
        if(window.shopperModels)detailHost.append(button('Use for predictions',()=>window.shopperModels.offer(saved)));
        const privateExport=button('Download private saved snapshot',async()=>{privateExport.disabled=true;try{const data=await api('retail/shoppers/snapshots/'+encodeURIComponent(id)+'?export=true');if(valid(ticket,'detail',request))download(data);}catch(error){if(valid(ticket,'detail',request))status.textContent=error.message;}finally{if(valid(ticket,'detail',request))privateExport.disabled=false;}});detailHost.append(privateExport);
        const rows=n('div');saved.rows.forEach(row=>{const article=n('article');article.append(n('h4',row.customer_id),n('p',`${row.activity.replaceAll('_',' ')} · ${row.frequency_orders} purchase orders · ${row.recency_days==null?'No in-window purchase':row.recency_days+' days since purchase'} · ${row.net_monetary_minor} ${report.currency} minor units, net`));
          article.append(button('Review this shopper',()=>{const form=n('form'),reason=field(form,'Why does this history need review?'),days=field(form,'Observation days after completion','number','30');reason.required=true;reason.maxLength=1000;days.min='1';days.max='90';days.required=true;
            const submit=n('button','Save proposed review');submit.type='submit';form.append(n('p','This is a human-selected review, not a churn prediction or permission to contact.'),submit);article.replaceChildren(n('h4',row.customer_id),form);
            mutation(form,submit,'review',()=>({command:'propose',snapshot_id:id,customer_id:row.customer_id,horizon_days:Number(days.value),reason:reason.value}),()=>{openSnapshot(id,offset);loadActions();},()=>valid(ticket,'detail',request));}));rows.append(article);});detailHost.append(rows);pager(detailHost,saved,next=>openSnapshot(id,next));
        const later=n('details');later.append(n('summary','Create a later snapshot from saved history'));const form=n('form'),cutoff=field(form,'Completed business day','date',report.cutoff),reason=field(form,'Snapshot reason');cutoff.required=true;reason.required=true;
        const submit=n('button','Save dated snapshot');submit.type='submit';form.append(submit);later.append(form);detailHost.append(later);
        mutation(form,submit,'snapshot',()=>({scope_id:saved.scope_id,expected_revision:saved.revision,cutoff:cutoff.value,history_start:report.history_start,recent_days:report.rules.recent_days,repeat_orders:report.rules.repeat_orders,high_value_minor:report.rules.high_value_minor,reason:reason.value}),result=>{loadSnapshots();openSnapshot(result.snapshot_id);},()=>valid(ticket,'detail',request));
      }catch(error){if(valid(ticket,'detail',request))detailHost.replaceChildren(n('p',error.message));}
    };
    const loadActions=async(offset=0)=>{
      const ticket=epoch,request=++actionRequest;actionHost.replaceChildren(n('p','Loading saved reviews…'));
      try{const page=await api('retail/shoppers/actions?offset='+offset);if(!valid(ticket,'action',request))return;actionHost.replaceChildren(n('h3','Reviewed follow-up'));
        if(!page.total)actionHost.append(n('p','No reviews saved. Open a shopper snapshot to propose a review. Approvals never send messages or alter sales.'));
        page.rows.forEach(action=>{
          const article=n('article');article.append(n('h4',action.customer_id+' · '+action.status),n('p',`${action.store_id} · ${action.source} · revision ${action.revision} · ${action.actor} · ${action.at}`),n('p',action.reason),n('p',action.action));
          if(action.owner)article.append(n('p','Assigned owner: '+action.owner));
          if(action.window_end)article.append(n('p',`Observation window: ${action.window_start} through ${action.window_end}`));
          if(action.outcome){const o=action.outcome;article.append(n('p',o.status==='pending'?'Pending: '+o.reason:`${o.orders} observed purchase orders · ${o.net_monetary_minor} ${action.currency} minor units, net. ${o.reason}`),n('p',o.interpretation));}
          const history=n('details'),historyBody=n('div');history.append(n('summary','Revision history'),historyBody);article.append(history);let historyRequest=0;
          const readHistory=async(skip=0)=>{const own=++historyRequest;historyBody.replaceChildren(n('p','Loading revisions…'));try{const data=await api('retail/shoppers/actions/'+encodeURIComponent(action.id)+'/history?offset='+skip);if(!valid(ticket,'action',request)||own!==historyRequest)return;historyBody.replaceChildren();data.rows.forEach(r=>historyBody.append(n('p',`${r.revision} · ${r.command} · ${r.actor} · ${r.at} · ${r.reason}${r.outcome?' · outcome '+r.outcome.status:''}`)));pager(historyBody,data,readHistory);}catch(error){if(valid(ticket,'action',request)&&own===historyRequest)historyBody.replaceChildren(n('p',error.message));}};
          history.ontoggle=()=>{if(history.open)readHistory();else historyRequest++;};
          if(action.status!=='rejected'){
            const form=n('form'),reason=field(form,'Review reason');reason.required=true;reason.maxLength=1000;
            const label=n('label','Next step'),select=n('select');const commands=action.status==='proposed'?['approve','reject']:action.status==='approved'?['complete']:['evaluate'];
            const labels={approve:'Approve review',reject:'Reject review',complete:'Record manual completion',evaluate:'Observe follow-up purchases'};commands.forEach(c=>{const option=n('option',labels[c]);option.value=c;select.append(option);});label.append(select);form.append(label);
            let owner=null,identity=null;
            if(action.status==='proposed'){
              const ownerLabel=n('label','Authorized owner'),choose=n('select');owner=choose;choose.append(n('option','Loading owners…'));ownerLabel.append(choose);form.append(ownerLabel);identity=field(form,'I verified the supplied identity and history','checkbox');
              (async()=>{try{const data=await api('retail/shoppers/owners?scope_id='+encodeURIComponent(action.scope_id));if(!valid(ticket,'action',request))return;choose.replaceChildren();const placeholder=n('option','Choose an owner');placeholder.value='';choose.append(placeholder);data.owners.forEach(value=>{const option=n('option',value);option.value=value;choose.append(option);});}catch(error){if(valid(ticket,'action',request)){choose.replaceChildren();status.textContent=error.message;}}})();
            }
            const submit=n('button','Save review step');submit.type='submit';form.append(submit);article.append(form);
            mutation(form,submit,'review',()=>({command:select.value,id:action.id,expected_revision:action.revision,reason:reason.value,owner:owner?.value||null,identity_verified:identity?.checked||false}),()=>loadActions(offset),()=>valid(ticket,'action',request));
          }
          actionHost.append(article);
        });pager(actionHost,page,loadActions);
      }catch(error){if(valid(ticket,'action',request))actionHost.replaceChildren(n('p',error.message));}
    };
    refreshAll=()=>{detailRequest++;detailHost.replaceChildren();loadSnapshots();loadActions();};
    details.append(button('Refresh saved shopper history',refreshAll));
    let loaded=false;details.ontoggle=()=>{if(details.open&&!loaded){loaded=true;refreshAll();}};
  }
  return {start,stop,offer};
})();
