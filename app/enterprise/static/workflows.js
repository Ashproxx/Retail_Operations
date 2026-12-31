'use strict';
// Keep the original forms mounted while moving between evidence and review.
window.workflowViews = (() => {
  const byId=id=>document.getElementById(id);
  const node=(tag,text,cls)=>{
    const el=document.createElement(tag);
    if(text!=null)el.textContent=text;
    if(cls)el.className=cls;
    return el;
  };
  const strip=byId('retail-switch');
  const views={decisions:'retail-decisions',models:'retail-models',shoppers:'retail-shoppers',questions:'workspace-questions'};
  const destinations={'replenishment-decisions':'decisions','shopper-history':'shoppers',
    'shopper-preview':'shoppers','shopper-models':'models','model-releases':'models'};
  const links=byId('record-links');
  let resize;
  const menu=byId('workspace-menu');
  const setMenu=open=>{
    menu.setAttribute('aria-expanded',String(open));
    menu.textContent=open?'Close menu':'Menu';
  };
  menu.onclick=()=>setMenu(menu.getAttribute('aria-expanded')!=='true');
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape' && menu.getAttribute('aria-expanded')==='true'){
      setMenu(false);menu.focus();
    }
  });
  window.matchMedia('(max-width:900px)').addEventListener('change',()=>setMenu(false));
  function reset(){
    strip.hidden=true;
    delete byId('workspace').dataset.panel;
    for(const id of Object.values(views))byId(id).hidden=false;
    byId('retail-operations').hidden=false;
    byId('reset').hidden=false;
    resize=null;
    setMenu(false);
    links.replaceChildren();
    links.hidden=true;
  }
  function show(key){
    if(strip.hidden)return;
    byId('workspace').dataset.panel=key;
    byId('retail-operations').hidden=!['stock','activity'].includes(key);
    for(const [panel,id] of Object.entries(views))byId(id).hidden=panel!==key;
    for(const button of strip.querySelectorAll('button')){
      button.setAttribute('aria-pressed',String(button.dataset.panel===key));
    }
    byId('reset').hidden=key!=='questions';
    if(key==='activity')resize?.();
    if(key==='questions') byId('message').focus({preventScroll:true});
  }
  function openLinked(){
    if(strip.hidden)return;
    const id=location.hash.slice(1);
    const key=id.startsWith('decision-')?'decisions':destinations[id];
    if(!key)return;
    show(key);
    const target=byId(id);
    if(target){
      const details=target.matches('details')?target:target.querySelector(':scope > details');
      if(details)details.open=true;
      target.tabIndex=-1;
      target.focus({preventScroll:true});
      target.scrollIntoView({block:'nearest'});
    }
  }
  window.addEventListener('hashchange',openLinked);
  strip.addEventListener('click',event=>{
    const button=event.target.closest('button');
    if(!button)return;
    if(location.hash && button.dataset.panel!=='decisions' && !location.hash.startsWith('#decision-')){
      history.replaceState(null,'',location.pathname+location.search);
    }
    show(button.dataset.panel);
  });
  function retail(onResize){
    resize=onResize;
    strip.hidden=false;
    show('stock');
    openLinked();
  }
  function stamp(value){
    const date=new Date(value);
    return value&&Number.isFinite(date.getTime())?date.toLocaleString('en-GB',{
      day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'
    })+' IST':'Time unavailable';
  }
  function record(kind,data){
    const target=byId('dataset-'+kind);
    let item=links.querySelector('a[href="#'+target.id+'"]');
    if(!data){
      item?.remove();
      links.hidden=!links.childElementCount;
      return;
    }
    if(!item){
      item=node('a');
      item.href='#'+target.id;
      target.tabIndex=-1;
      item.onclick=event=>{
        if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
        event.preventDefault();
        history.replaceState(null,'',item.href);
        target.focus({preventScroll:true});
        target.scrollIntoView({block:'start'});
      };
      if(kind==='products')links.prepend(item);else links.append(item);
    }
    const m=data.metrics;
    let title=kind==='products'?'Product catalog':'Employment status',note='Snapshot · '+data.source;
    if(data.live){
      const product=kind==='products';
      title=product?'On-hand inventory':'Staff attendance';
      const unknown=m[product?'Unknown balances':'Unknown attendance'];
      note=(unknown==null?'Coverage unavailable':unknown+' unknown '+(product?'balances':'attendance records'))+' · '+stamp(data.as_of);
    }
    item.replaceChildren(node('strong',title+' ↓'),node('span',note));
    links.hidden=false;
  }
  function attendance(parent,data){
    const m=data.metrics, count=m['On duty'], unknown=m['Unknown attendance'];
    const hero=node('section',null,'work-finding'), lead=node('div'), ledger=node('dl');
    lead.append(node('p','Simulated attendance · '+stamp(data.as_of),'work-label'),
      node('h2',!m.Employees?'No staff records in scope':count==null||unknown===m.Employees?'Attendance is unknown':count+' recorded on duty'),
      node('p','A clock-in during a scheduled shift counts until clock-out or shift end. Missing attendance stays unknown.'));
    for(const [label,value] of [['Employees in scope',m.Employees],['Recorded on duty',unknown===m.Employees?'Unknown':count],['Attendance unknown',unknown]]){
      ledger.append(node('dt',label),node('dd',value??'Unknown'));
    }
    hero.append(lead,ledger);
    if(data.completed_through){
      lead.append(node('p','Simulation completed through '+data.completed_through+'. Today’s shifts are not included.','work-label'));
    }
    parent.replaceChildren(hero);
  }
  return {reset,retail,show,record,attendance,stamp};
})();
