import React, {useEffect, useRef, useState} from 'react';
import {motion, useReducedMotion} from 'motion/react';
import {
  ArrowDownRight, ArrowUpRight, CalendarDays, ChevronDown, ChevronLeft, ChevronRight,
  Download, FileSpreadsheet, FileText, RotateCcw, ScanLine, Table2, X
} from 'lucide-react';
import ReportChart from './ReportChart';
import {display, title} from './api';

const ENDPOINT = 'specialists/dashboard';
const pageSize = 8;
const downloads = [['pdf','PDF',FileText], ['xlsx','Excel',FileSpreadsheet], ['csv','CSV',Table2]];
const recordNames = {
  sales:'Daily sales', inventory:'Stock positions', workforce:'Capacity by day',
  projects:'Project details', clients:'Service deadlines'
};
const money = new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:2});
const dateText = new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'});
const shift = (input, days) => new Date(Date.parse(input)+86400000*days).toISOString().slice(0,10);
const asDate = day => dateText.format(new Date(day));
const valueText = (amount, unit) => amount == null ? 'Unknown' :
  unit === 'paise' ? money.format(amount/100) : display(amount)+(unit==='h'?' h':'');
const cellText = (k,v) => {
  if(v == null) return 'Unknown';
  if(k.endsWith('paise')) return money.format(v/100);
  if(['day','prior_day','date','sla_due'].includes(k)) return asDate(v);
  if(['rag','status','recorded_priority'].includes(k)) return title(v);
  return display(v);
};
const columnName = name => name.replace('(paise)','(₹)');

function Filters({section, options, client, filters, setFilters, reset}) {
  const sales = section==='sales';
  const products = sales || section==='inventory';
  const [preset, setPreset] = useState('28');
  const [draft,setDraft] = useState(filters);
  const update = (key, value) => setFilters(old=>({...old,[key]:value || undefined}));
  const choose = days => {
    setPreset(days);
    if(days==='custom') {setDraft(filters);return;}
    setFilters(old=>({...old,start:shift(options.as_of,-Number(days)),end:shift(options.as_of,-1)}));
  };
  const badRange = !draft.start || !draft.end || draft.start>draft.end || shift(draft.start,59)<draft.end;
  return <div className="filter-block">
    <div className="filter-set">
      {sales && <label>Period<div className="period-picker"><CalendarDays size={15}/>
        <select aria-label="Period" value={preset} onChange={e=>choose(e.target.value)}>
          {[7,28,56].map(n=><option key={n} value={n}>Last {n} days</option>)}
          <option value="custom">Custom dates</option>
        </select></div></label>}
      {products ? <>
        <label>Location<select value={filters.location_id || ''} onChange={e=>update('location_id',e.target.value)}>
          <option value="">{sales?'All home stores':'All locations'}</option>
          {options.locations.filter(l=>!sales || l.id!=='location-1').map(l=><option key={l.id} value={l.id}>{l.name}</option>)}
        </select></label>
        <label className="product-filter">Product<select value={filters.sku_id || ''} onChange={e=>update('sku_id',e.target.value)}>
          <option value="">All products</option>
          {options.skus.filter(s=>s.client_id===client).map(s=>
            <option key={s.id} value={s.id}>{s.id} · {s.name} · {s.color} / {s.size}</option>)}
        </select></label></> : client==='company' ?
        <label>Simulated department<select value={filters.department || ''} onChange={e=>update('department',e.target.value)}>
          <option value="">All departments</option>
          {[1,2,3,4].map(n=><option key={n} value={n}>Department {n}</option>)}
        </select></label> :
        <label>Project<select value={filters.project_id || ''} onChange={e=>update('project_id',e.target.value)}>
          <option value="">All projects</option>{options.projects.filter(p=>p.client_id===client).map(p=>
            <option key={p.id} value={p.id}>{p.name}</option>)}
        </select></label>}
      <button className="reset-filters" onClick={()=>{reset();setPreset('28');}}><RotateCcw size={14}/>Reset</button>
    </div>
    {sales && preset==='custom' && <form className="date-set" onSubmit={e=>{
      e.preventDefault();
      if(!badRange) setFilters(old=>({...old,start:draft.start,end:draft.end}));
    }}>
      {['start','end'].map(key=><label key={key}>{title(key)} date<input required type="date"
        min={shift(options.as_of,-365)} max={shift(options.as_of,-1)} value={draft[key]}
        onChange={e=>setDraft({...draft,[key]:e.target.value})}/></label>)}
      <button disabled={badRange}>Apply dates</button>
      {badRange && <small role="alert">Select 1 to 60 consecutive days.</small>}
    </form>}
  </div>;
}

function ExportMenu({api, data, refresh}) {
  const menu = useRef(null), active = useRef(true);
  const [busy,setBusy] = useState(''), [error,setError] = useState('');
  useEffect(()=>{
    const root = menu.current;
    const close = e => {if(!root.contains(e.target)) root.open=false;};
    document.addEventListener('pointerdown',close);
    return ()=>{active.current=false; document.removeEventListener('pointerdown',close);};
  },[]);
  async function save(ext) {
    if(busy) return;
    setBusy(ext);setError('');
    menu.current.open=false;
    menu.current.querySelector('summary').focus();
    try {
      const blob = await api(ENDPOINT+'?format='+ext,data.filters,'POST',data.revision);
      if(!active.current) return;
      const link = document.createElement('a');
      link.href=URL.createObjectURL(blob);
      link.download='retailops-'+data.filters.section+'-'+data.as_of+'.'+ext;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    } catch(e) {if(active.current) setError(e.message);}
    finally {if(active.current) setBusy('');}
  }
  return <div className="report-export">
    <details ref={menu} onKeyDown={e=>{
      if(e.key==='Escape'){menu.current.open=false;menu.current.querySelector('summary').focus();}
    }} onBlur={e=>{if(e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open=false;}}>
      <summary><Download size={16}/>{busy?'Preparing…':'Export'}<ChevronDown size={14}/></summary>
      <div><small>All {data.rows.length} filtered rows</small>
        {downloads.map(([ext,name,Icon])=><button key={ext} disabled={!!busy} onClick={()=>save(ext)}>
          <Icon size={16}/>{name}</button>)}
      </div>
    </details>
    {error && <span className="error" role="alert">{error}<button onClick={refresh}>Refresh data</button></span>}
  </div>;
}

function Measures({metrics}) {
  return <dl className="measure-strip">{metrics.map(m=>{
    const delta = m.value==null || m.previous==null || m.previous===0 ? null :
      (m.value-m.previous)*100/Math.abs(m.previous);
    const Arrow = delta<0?ArrowDownRight:ArrowUpRight;
    return <div key={m.label}><dt>{m.label}</dt><dd>{valueText(m.value,m.unit)}</dd>
      {'previous' in m && <dd className="prior">
        {delta!==null && delta!==0 && <Arrow size={14}/>}
        {delta!==null && <b>{delta>0?'+':''}{delta.toFixed(1)}%</b>}
        <span>vs {valueText(m.previous,m.unit)}</span>
      </dd>}
    </div>;
  })}</dl>;
}

function Detail({row,columns,dismiss}) {
  const dialog = useRef(null);
  useEffect(()=>{
    const el = dialog.current;
    el.showModal();
    return ()=>el.close();
  },[]);
  return <dialog ref={dialog} aria-labelledby="detail-title" onClose={dismiss} className="row-dialog">
    <div className="row-head"><h2 id="detail-title">Record details</h2>
      <button aria-label="Close details" onClick={()=>dialog.current.close()}><X size={18}/></button></div>
    <dl>{Object.entries(columns).map(([k,name])=><div key={k}>
      <dt>{columnName(name)}</dt><dd>{cellText(k,row[k])}</dd></div>)}</dl>
  </dialog>;
}

function Records({data,open}) {
  const {columns,rows,filters} = data;
  const [page,setPage]=useState(0);
  const [sort,setSort]=useState(null);
  const start = page*pageSize;
  const ordered = sort ? [...rows].sort((a,b)=>{
    const x=a[sort.key], y=b[sort.key];
    if(x==null || y==null) return Number(x==null)-Number(y==null);
    return sort.order*(typeof x==='number'?x-y:String(x).localeCompare(String(y), 'en', {numeric:true}));
  }) : rows;
  const entries = Object.entries(columns);
  return <section className="records panel" aria-labelledby="records-title">
    <div className="row-head"><h2 id="records-title">{recordNames[filters.section]}</h2>
      <small role="status">{start+1}–{Math.min(start+pageSize,rows.length)} of {rows.length}</small></div>
    <div className="grid-scroll" role="region" aria-label="Report table" tabIndex={0}>
      <table><caption className="sr-only">All filtered rows. Sort by a column or select a row identifier to inspect it.</caption>
        <thead><tr>{entries.map(([k,v])=><th key={k} scope="col"
          aria-sort={sort?.key===k?(sort.order===1?'ascending':'descending'):undefined}>
          <button onClick={()=>{setSort({key:k,order:sort?.key===k?-sort.order:1});setPage(0);}}>
            {columnName(v)} {sort?.key===k?(sort.order===1?'↑':'↓'):'↕'}
          </button></th>)}</tr></thead>
        <tbody>{ordered.slice(start,start+pageSize).map((r,i)=>
          <tr key={i}>{entries.map(([k],j)=>j===0?
            <th scope="row" key={k}><button onClick={()=>open(r)}>{cellText(k,r[k])}<ArrowUpRight size={13}/></button></th>:
            <td key={k}>{cellText(k,r[k])}</td>)}</tr>)}</tbody>
      </table>
    </div>
    {rows.length>pageSize && <div className="pager">
      <button disabled={!page} onClick={()=>setPage(page-1)}><ChevronLeft size={15}/>Previous</button>
      <span>Page {page+1} of {Math.ceil(rows.length/pageSize)}</span>
      <button disabled={start+pageSize>=rows.length} onClick={()=>setPage(page+1)}>Next<ChevronRight size={15}/></button>
    </div>}
  </section>;
}

function highlight(data) {
  const {filters,rows} = data;
  const largest = (list, score) => list.reduce((best,r)=>
    !best || score(r)>score(best) ? r : best,null);
  if(filters.section==='sales') {
    const paired=rows.filter(r=>r.revenue_paise!=null && r.prior_revenue_paise!=null);
    const delta=r=>r.revenue_paise-r.prior_revenue_paise;
    const row=largest(paired,r=>Math.abs(delta(r)));
    if(!row) return ['No days have both current and prior sales records for this selection.'];
    if(!delta(row)) return ['Net sales matched on all '+paired.length+' comparable days.',row];
    const change = money.format(Math.abs(delta(row))/100)+(delta(row)>0?' higher':' lower');
    return ['Sales were '+change+' on '+asDate(row.day)+' than on '+asDate(row.prior_day)+
      ', the largest change across '+paired.length+' comparable days.',row];
  }
  if(filters.section==='inventory') {
    if(!rows.some(r=>r.on_hand!=null)) return ['No stock counts are recorded for this selection.'];
    const zero=rows.filter(r=>r.on_hand===0);
    const byLocation=new Map();
    for(const row of zero) byLocation.set(row.location,(byLocation.get(row.location)||0)+1);
    const row=largest(zero,r=>byLocation.get(r.location));
    return row ? [row.location+' has zero units on hand for '+byLocation.get(row.location)+' of the '+
      rows.filter(r=>r.location===row.location).length+' selected SKUs.',row] :
      ['No zero counts among the recorded stock positions.'];
  }
  if(filters.section==='workforce') {
    const row=largest(rows.filter(r=>r.capacity_hours>0 && r.assigned_capacity_hours!=null),
      r=>r.assigned_capacity_hours/r.capacity_hours);
    if(!row) return ['No working day has comparable capacity and assignment records.'];
    return ['Highest share of capacity assigned on '+asDate(row.date)+'. '+display(row.assigned_capacity_hours)+
      ' of '+display(row.capacity_hours)+' hours are allocated in this scope.',row];
  }
  if(filters.section==='projects') {
    const row=largest(rows.filter(r=>r.blocked_count!=null && r.task_count>0),r=>r.blocked_count/r.task_count);
    if(!row) return ['No projects have a comparable task count.'];
    if(!row.blocked_count) return ['No blocked tasks in projects with recorded task counts.',row];
    return [row.name+' has '+row.blocked_count+' blocked tasks out of '+row.task_count+
      (rows.length>1?', the highest share in this selection.':'.'),row];
  }
  const row=largest(rows.filter(r=>r.status!=='resolved' && r.days_until_sla!=null && r.days_until_sla<0),
    r=>-r.days_until_sla);
  return row?['Longest overdue open ticket. '+row.id+' is '+(-row.days_until_sla)+' days past its service deadline.',row]:
    ['No open ticket with a recorded service deadline is overdue.'];
}

function hasObservations({rows,filters}) {
  return rows.length>0 && (filters.section!=='sales' || rows.some(r=>r.units!=null));
}

function Finding({data}) {
  const [expanded,setExpanded] = useState(false);
  const [finding,record] = highlight(data);
  const pair = data.filters.section==='sales' && record && [
    [record.day, record.revenue_paise], [record.prior_day,record.prior_revenue_paise]
  ];
  return <section className="auto-finding" aria-label="Automatic check">
    <div>
      <p>{finding}</p>
      <div className="finding-actions">
        <span><ScanLine size={17} aria-hidden="true"/>Automatic check · {data.rows.length} {data.rows.length===1?'row':'rows'}</span>
        {record && <button onClick={()=>setExpanded(true)}>View record <ArrowUpRight size={15}/></button>}
      </div>
    </div>
    {pair && <dl aria-label="Compared sales">
      {pair.map(([day,value])=><div key={day}><dt>{asDate(day)}</dt><dd>{money.format(value/100)}</dd></div>)}
    </dl>}
    {expanded && <Detail row={record} columns={data.columns} dismiss={()=>setExpanded(false)}/>}
  </section>;
}

function Content({data}) {
  const [detail,open] = useState(null);
  const reduced=useReducedMotion();
  const {rows} = data;
  const missing = !hasObservations(data);
  return <motion.div className="report-body" initial={reduced?false:{opacity:0,y:4}}
    animate={{opacity:1,y:0}} transition={{duration:.18,ease:'easeOut'}}>
    <span className="sr-only" role="status">{data.title} loaded. {rows.length} rows.</span>
    {missing ? <div className="report-state" role="status"><h2>No observations</h2>
      <p>There are no recorded values for this selection. Try a different filter or reset the report.</p></div> :
      <><Measures metrics={data.metrics}/>
        <ReportChart data={data} open={open}/>
        <Records data={data} open={open}/>
      </>}
    <p className="report-note">{data.note}</p>
    {detail && <Detail row={detail} columns={data.columns} dismiss={()=>open(null)}/>}
  </motion.div>;
}

export default function Dashboard({section,label,api,options,client}) {
  const defaults = section==='sales'?{start:shift(options.as_of,-28),end:shift(options.as_of,-1)}:{};
  const [filters,setFilters] = useState(defaults);
  const [retry,setRetry]=useState(0), [result,setResult]=useState(null);
  const query = JSON.stringify({section,...(client==='company'?{company:true}:{client_id:client}),...filters});
  const id = query+'-'+retry;
  const current = result?.id===id?result:null;
  useEffect(()=>{
    let active=true;
    setResult(null);
    api(ENDPOINT,JSON.parse(query)).then(data=>{if(active)setResult({id,data});})
      .catch(e=>{if(active)setResult({id,error:e.message});});
    return ()=>{active=false;};
  },[api,query,id]);
  return <div className="dashboard">
    <div className="report-heading">
      <div><h1>{label}</h1>
        <p>Simulated snapshot · {asDate(options.as_of)}
          {section==='sales' && <span>Showing {asDate(filters.start)} – {asDate(filters.end)}</span>}
        </p>
      </div>
      {current?.data && <ExportMenu key={id} api={api} data={current.data} refresh={()=>setRetry(n=>n+1)}/>}
    </div>
    {current?.data && hasObservations(current.data) && <Finding key={id} data={current.data}/>}
    <Filters {...{section,options,client,filters,setFilters}} reset={()=>setFilters(defaults)}/>
    {current?.error ? <div role="alert" className="report-state">
      <h2>Couldn’t load this report</h2><p>{current.error}</p>
      <button onClick={()=>setRetry(n=>n+1)}>Retry report</button></div> :
      current?.data?<Content key={id} data={current.data}/>:
        <div className="report-state loading-report" role="status">Loading {label.toLowerCase()}…</div>}
  </div>;
}
