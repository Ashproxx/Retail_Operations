import React, {useCallback, useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import RealWorkspace from './RealWorkspace';
import '../../app/enterprise/static/session-controls.js';
import '../../app/enterprise/static/briefing.js';
import {createApi, title} from './api';
import {Answer} from './Evidence';
import Inbox from './Inbox';
import './style.css';

function Briefing({api}) {
  useEffect(() => {window.dailyBriefing.start(api).catch(()=>{}); return () => window.dailyBriefing.stop();}, [api]);
  return <section><h2>Yesterday, at a glance</h2><p className="muted">Sales cover the previous business day in India. Compare the same stores, clients and date when checking the assistant’s figures.</p><div id="daily-briefing"/></section>;
}

function Analysis({api, options, client}) {
  const [message,setMessage] = useState(''), [turns,setTurns] = useState([]), [busy,setBusy] = useState(false), [error,setError] = useState('');
  const [project,setProject] = useState(''), [sku,setSku] = useState(''), [location,setLocation] = useState('');
  const incompleteInventory = !!sku && !location;
  const conversation = useRef(crypto.randomUUID()), generation = useRef(0), locked = useRef(false), input = useRef(null);
  useEffect(() => () => {generation.current++;}, []);
  function reset() {generation.current++; locked.current=false; setBusy(false); setTurns([]); setError(''); conversation.current=crypto.randomUUID(); input.current?.focus();}
  async function ask(e) {
    e.preventDefault(); if (locked.current || !message.trim() || incompleteInventory) return;
    locked.current=true; setBusy(true); setError('');
    const current = generation.current, question = message.trim();
    try {
      const data = await api('supervisor/chat',{message:question,session_id:conversation.current,client_id:client,...(project?{project_id:project}:{}),...(sku?{sku_id:sku}:{}),...(location?{location_id:location}:{})});
      if(current !== generation.current) return;
      setTurns(t=>[...t,{question,answer:data}]); setMessage('');
    } catch(e) {if(current === generation.current) setError(e.message);}
    finally {if(current === generation.current) {locked.current=false;setBusy(false);}}
  }
  const available = options.clients.find(c=>c.id===client)?.agents || [];
  return <section aria-labelledby="analysis-title"><div className="section-heading"><div><h2 id="analysis-title">One question. Connected evidence.</h2><p>Ask about this client’s stock, workforce, projects or support. Follow up in the same conversation.</p></div><button onClick={reset}>New conversation</button></div>
    <p className="source-note">Synthetic snapshot · {options.as_of} · Not today’s live data. Available readers: {available.map(title).join(', ')}.</p>
    <label className="project-choice">Project scope<select aria-label="Project scope" value={project} onChange={e=>{setProject(e.target.value);reset();}}><option value="">Whole client</option>{options.projects.filter(p=>p.client_id===client).map(p=><option key={p.id} value={p.id}>{p.name} · {p.id}</option>)}</select></label>
    {available.includes('inventory') && <details className="inventory-scope"><summary>Narrow inventory analysis</summary><p className="muted" id="inventory-scope-help">Choose a catalog SKU and a location for item-level stock, forecast and supplier evidence. Leave the SKU unselected to analyse the client’s portfolio. Changing scope starts a new conversation.</p><div className="inventory-selectors"><label>Catalog SKU<select aria-label="Catalog SKU" aria-describedby="inventory-scope-help" value={sku} onChange={e=>{setSku(e.target.value);reset();}}><option value="">All authorized SKUs</option>{(options.skus||[]).filter(s=>s.client_id===client).map(s=><option key={s.id} value={s.id}>{[s.id,s.name,s.size,s.color].filter(Boolean).join(' · ')}</option>)}</select></label><label>Inventory location<select aria-label="Inventory location" value={location} onChange={e=>{setLocation(e.target.value);reset();}}><option value="">{sku?'Choose a location':'All authorized locations'}</option>{options.locations.map(l=><option key={l.id} value={l.id}>{l.name} · {l.id}</option>)}</select></label></div>{incompleteInventory && <p role="status">Choose an inventory location to ask about this SKU.</p>}</details>}
    {!turns.length && <div className="starting-point"><h3>Start with the bigger picture</h3><p>Try “Give me an executive summary” or select a project and ask “What needs attention?” The assistant will ask for details when a question needs a specific record.</p><button onClick={()=>{setMessage('Give me an executive summary');input.current?.focus();}}>Use executive summary question</button></div>}
    <div className="turns">{turns.map((turn,i)=><article key={i} className="turn"><h3 className="question">{turn.question}</h3><p className="muted">Synthetic · Data as of {[...new Set(Object.values(turn.answer.results).map(r=>r.as_of))].join(', ') || options.as_of}</p><Answer answer={turn.answer}/></article>)}</div>
    <form className="composer" onSubmit={ask}><label htmlFor="question">Ask RetailOps</label><textarea ref={input} id="question" value={message} maxLength={2000} disabled={busy} onChange={e=>setMessage(e.target.value)} placeholder="What needs my attention for this client?" onKeyDown={e=>{if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing){e.preventDefault();e.currentTarget.form.requestSubmit();}}}/><div className="flex justify-between items-center gap-4 flex-wrap"><small>Enter to ask · Shift + Enter for a new line</small><button className="primary" disabled={busy || !message.trim() || incompleteInventory}>{busy?'Analysing…':'Ask assistant'}</button></div></form>
    {busy && <p role="status">Request in progress. Actual tool results and timings will appear when it finishes.</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

function Workspace({api, end, cookie}) {
  const [options,setOptions] = useState(null), [client,setClient] = useState(''), [error,setError] = useState('');
  const [tab,setTab] = useState('briefing');
  useEffect(()=>{let live=true;api('supervisor/options').then(data=>{if(live){setOptions(data);setClient(data.clients[0]?.id||'');}}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[api]);
  if (options?.source==='REAL') return <RealWorkspace api={api} options={options} end={end}/>;
  const nav = [['briefing','Daily briefing'],['analysis','Assistant'],...(options?.inbox.read?[['inbox','Draft inbox']]:[])];
  const role = options?.target_role || (options && title(options.role));
  return <div className="app-shell"><a className="skip" href="#main">Skip to workspace</a><aside className="sidebar"><a href="/models" className="brand"><span className="brand-mark">r.</span>retailops</a><nav aria-label="Workspace">{nav.map(([id,label])=><button key={id} aria-current={tab===id?'page':undefined} onClick={()=>setTab(id)}>{label}</button>)}</nav><details className="more-workflows"><summary>Existing workflows</summary><a href="/retail?workspace=unified">Retail operations & decisions</a><a href="/employee-work?workspace=unified">Teams & projects</a><a href="/management?workspace=unified">Business records</a><a href="/datasets?workspace=unified">Source records</a>{cookie && document.cookie.includes("retailops_csrf=") && <a href="/login?sessions">Account security</a>}</details><div className="sidebar-foot"><strong>Local workspace</strong><p>Source-backed analysis.<br/>Human-reviewed actions.</p></div></aside>
    <div className="workspace">
      <header className="topbar"><span>{role || 'Your workspace'}
        {options?.target_role && role.toLowerCase()!==options.role.toLowerCase() && ' · '+title(options.role)}
      </span><button onClick={end}>{cookie?'Sign out':'Disconnect'}</button></header>
      <main id="main" tabIndex={-1}><div className="page-heading"><h1>Your operations, together.</h1><p>Review yesterday. Understand today’s questions. Decide what happens next.</p></div>
      {error && <p role="alert" className="error">{error}</p>}
      {tab!=='briefing' && options && <div className="scope-bar"><label>Client<select aria-label="Client" value={client} onChange={e=>setClient(e.target.value)}>{options.clients.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label><span className="tag">Synthetic demo</span></div>}
      <div hidden={tab!=='briefing'}>{options && <Briefing api={api}/>}</div>
      {tab!=='briefing' && !options && <p role="status">Loading authorized clients…</p>}
      {tab!=='briefing' && options && !client && <p>No clients are available for this account. An administrator must assign access.</p>}
      {options && client && <div hidden={tab!=='analysis'}><Analysis key={client} api={api} options={options} client={client}/></div>}
      {tab==='inbox' && options && client && <Inbox key={client} api={api} options={options} client={client}/>}
    </main><footer>RetailOps · Analysis is advisory. Unknown values remain unknown.</footer></div></div>;
}

function App() {
  const [real,setReal] = useState(false);
  const [connection,setConnection] = useState(null), [token,setToken] = useState(''), [notice,setNotice] = useState(''), [checking,setChecking] = useState(true), [retryLogout,setRetryLogout] = useState(false);
  const apiRef = useRef(null);
  const expire = useCallback(()=>{apiRef.current?.close();apiRef.current=null;setConnection(null);setToken('');setNotice('Your session ended. Sign in or reconnect to continue.');},[]);
  const connect = useCallback((value,cookie)=>{apiRef.current?.close();const api=createApi(value,expire);apiRef.current=api;setConnection({api,cookie});setToken('');setNotice('');},[expire]);
  useEffect(()=>{let live=true;fetch('/api/auth/session',{cache:'no-store'}).then(async r=>{if(r.status===401){if(live)setNotice('Sign in to open your workspace.');return;}const data=await r.json();if(live)setReal(data.source==='REAL');if(live&&data.enabled)connect('',true);}).catch(()=>{if(live)setNotice('Could not check your session. Reconnect or sign in.');}).finally(()=>{if(live)setChecking(false);});return()=>{live=false;apiRef.current?.close();};},[connect]);
  async function logoutCookie() {
    setRetryLogout(false);
    try {const r=await fetch('/api/auth/logout',{method:'POST'});if(!r.ok)throw Error();setNotice('Signed out.');}
    catch {setRetryLogout(true);setNotice('Workspace cleared. Sign-out could not be confirmed; retry sign-out before leaving this device.');}
  }
  async function end() {
    const cookie=connection.cookie;apiRef.current?.close();apiRef.current=null;setConnection(null);setToken('');
    if(cookie) {setChecking(true);await logoutCookie();setChecking(false);}
    else setNotice('Disconnected. Workspace data cleared.');
  }
  if(connection) return <Workspace key={connection.api} api={connection.api} cookie={connection.cookie} end={end}/>;
  return <main className="connect-page"><a href="/models" className="brand"><span className="brand-mark">r.</span>retailops</a><h1>Your operations workspace.</h1><p>{real?'Real store ledger · Connect with your assigned access token.':'Sign in to review your briefing, ask the assistant and review saved drafts.'}</p>{notice && <p role="status">{notice}</p>}{retryLogout && <button onClick={logoutCookie}>Retry sign-out</button>}{checking?<p role="status">Checking your session…</p>:<>{!real && <a className="primary button-link" href="/login">Sign in</a>}<details open={real || undefined}><summary>Connect with a local access token</summary><form onSubmit={e=>{e.preventDefault();if(token.trim())connect(token.trim(),false);}}><label>Access token<input type="password" autoComplete="off" value={token} onChange={e=>setToken(e.target.value)} required/></label><button>Connect workspace</button><small>Kept in memory for this tab only.</small></form></details></>}</main>;
}

createRoot(document.getElementById('root')).render(<App/>);
