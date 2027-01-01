import React, {useCallback, useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import RealWorkspace from './RealWorkspace';
import '../../app/enterprise/static/session-controls.js';
import '../../app/enterprise/static/studio/opening.js';
import '../../app/enterprise/static/briefing.js';
import {createApi, title} from './api';
import {Answer} from './Evidence';
import Inbox from './Inbox';
import {MotionConfig, motion, useReducedMotion} from 'motion/react';
import {
  ArrowUpRight, Boxes, BriefcaseBusiness, ChartNoAxesCombined, ChevronRight,
  ContactRound, Inbox as InboxIcon, LogOut, Menu, MessageCircle, NotebookText, UsersRound, X
} from 'lucide-react';
import './style.css';
import './dashboard.css';
import './opening.css';

const Dashboard = React.lazy(() => import('./Dashboard'));
const dashboards = [
  ['sales', 'Sales', ChartNoAxesCombined, 'inventory'],
  ['inventory', 'Inventory', Boxes, 'inventory'],
  ['workforce', 'Workforce', UsersRound, 'employees'],
  ['projects', 'Projects', BriefcaseBusiness, 'projects'],
  ['clients', 'Client relations', ContactRound, 'clients'],
];


function Briefing({api}) {
  useEffect(() => {window.dailyBriefing.start(api).catch(()=>{}); return () => window.dailyBriefing.stop();}, [api]);
  return <section className="briefing" aria-label="Previous day">
    <div id="daily-briefing"/></section>;
}

function Analysis({api, options, client}) {
  const [message,setMessage] = useState(''), [turns,setTurns] = useState([]), [busy,setBusy] = useState(false), [error,setError] = useState('');
  const [project,setProject] = useState(''), [sku,setSku] = useState(''), [location,setLocation] = useState('');
  const incompleteInventory = !!sku && !location;
  const latest = useRef(null);
  useEffect(() => {
    const answer = latest.current;
    if (!answer?.getClientRects().length || document.activeElement!==document.body) return;
    answer.focus({preventScroll:true});
    answer.scrollIntoView({block:'start'});
  }, [turns]);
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
  return <section className="analysis" aria-labelledby="analysis-title">
    <div className="section-heading">
      <div>
        <h2 id="analysis-title">{turns.length?'Conversation':'What needs your attention?'}</h2>
        <p className="source-note">Synthetic snapshot · {options.as_of} · {available.map(title).join(', ')}</p>
      </div>
      <button onClick={reset}>New conversation</button>
    </div>
    <div className="analysis-scope">
    <label className="project-choice">Project scope<select aria-label="Project scope" value={project} onChange={e=>{setProject(e.target.value);reset();}}><option value="">Whole client</option>{options.projects.filter(p=>p.client_id===client).map(p=><option key={p.id} value={p.id}>{p.name} · {p.id}</option>)}</select></label>
    {available.includes('inventory') && <details className="inventory-scope"><summary>Narrow inventory analysis</summary><p className="muted" id="inventory-scope-help">Choose a catalog SKU and a location for item-level stock, forecast and supplier evidence. Leave the SKU unselected to analyse the client’s portfolio. Changing scope starts a new conversation.</p><div className="inventory-selectors"><label>Catalog SKU<select aria-label="Catalog SKU" aria-describedby="inventory-scope-help" value={sku} onChange={e=>{setSku(e.target.value);reset();}}><option value="">All authorized SKUs</option>{(options.skus||[]).filter(s=>s.client_id===client).map(s=><option key={s.id} value={s.id}>{[s.id,s.name,s.size,s.color].filter(Boolean).join(' · ')}</option>)}</select></label><label>Inventory location<select aria-label="Inventory location" value={location} onChange={e=>{setLocation(e.target.value);reset();}}><option value="">{sku?'Choose a location':'All authorized locations'}</option>{options.locations.map(l=><option key={l.id} value={l.id}>{l.name} · {l.id}</option>)}</select></label></div>{incompleteInventory && <p role="status">Choose an inventory location to ask about this SKU.</p>}</details>}
    </div>
    {!turns.length && <div className="starting-point">
      <p>Check the selected client across the available teams. Each answer shows its sources and which checks ran.</p>
      <button onClick={()=>{setMessage('Give me an executive summary');input.current?.focus();}}>Use executive summary question <ArrowUpRight size={16}/></button>
    </div>}
    <div className="turns">{turns.map((turn,i)=><article key={i} className="turn">
      <h3 ref={i===turns.length-1?latest:null} tabIndex={-1} className="question">{turn.question}</h3>
      <p className="muted">Synthetic · Data as of {[...new Set(Object.values(turn.answer.results).map(r=>r.as_of))].join(', ') || options.as_of}</p>
      <Answer answer={turn.answer}/>
    </article>)}</div>
    <form className="composer" onSubmit={ask}><label htmlFor="question">Ask RetailOps</label><textarea ref={input} id="question" value={message} maxLength={2000} disabled={busy} onChange={e=>setMessage(e.target.value)} placeholder="What needs my attention for this client?" onKeyDown={e=>{if(e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing){e.preventDefault();e.currentTarget.form.requestSubmit();}}}/><div className="flex justify-between items-center gap-4 flex-wrap"><small>Enter to ask · Shift + Enter for a new line</small><button className="primary" disabled={busy || !message.trim() || incompleteInventory}>{busy?'Analysing…':'Ask assistant'}</button></div></form>
    {busy && <p className="request-status" role="status">Checking authorized records. The completed response will show which checks ran.</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </section>;
}

function Workspace({api, end, cookie}) {
  const [options, setOptions] = useState(null);
  const [error, setError] = useState(''), [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    setError('');
    api('supervisor/options').then(data => {
      if (live) setOptions(data);
    }).catch(e => {if (live) setError(e.message);});
    return () => {live=false;};
  }, [api, retry]);
  if (!options) return <main>
    {error ? <div role="alert" className="error">{error} <button onClick={()=>setRetry(n=>n+1)}>Retry access check</button></div>
      : <p role="status">Loading authorized clients…</p>}
    <button onClick={end}>{cookie?'Sign out':'Disconnect'}</button>
  </main>;
  if (options.source === 'REAL') return <RealWorkspace api={api} options={options} end={end}/>;
  return <SyntheticWorkspace api={api} options={options} end={end} cookie={cookie}/>;
}

function SyntheticWorkspace({api, options, end, cookie}) {
  const [client, setClient] = useState(options.clients[0]?.id || '');
  const [tab, setTab] = useState('briefing');
  const [company, setCompany] = useState(false);
  const [expanded,setExpanded] = useState(false);
  const menu = useRef(null);
  const reduced = useReducedMotion();
  const nav = [['briefing','Daily briefing',NotebookText], ['analysis','Assistant',MessageCircle]];
  if (options?.inbox.read) nav.push(['inbox','Draft inbox',InboxIcon]);
  const access = id => dashboards.filter(([, , , agent]) =>
    options?.clients.find(c => c.id === id)?.agents.includes(agent));
  const reports = access(client);
  const report = reports.find(([id]) => id === tab);
  const label = (report || nav.find(([id]) => id === tab))[1];
  const role = options?.target_role || (options && title(options.role));
  useEffect(() => {document.title = label+' · RetailOps';}, [label]);
  function choose(id) {
    setExpanded(false);
    setCompany(false);
    setTab(id);
    document.getElementById('main')?.focus({preventScroll:true});
    window.scrollTo(0,0);
  }
  function changeClient(id) {
    setCompany(id === 'company');
    if (id === 'company') return;
    if (report && !access(id).some(([key]) => key === tab)) setTab('briefing');
    setClient(id);
  }
  function item([id,name,Icon]) {
    return <button key={id} aria-current={tab===id?'page':undefined} onClick={()=>choose(id)}>
      {tab===id && <motion.span className="current-view" aria-hidden="true" layoutId={reduced?undefined:'view'}
        transition={{type:'spring', stiffness:470, damping:41}}/>}
      <Icon size={17} aria-hidden="true"/>{name}
    </button>;
  }
  return <MotionConfig reducedMotion="user"><div className="app-shell">
    <a className="skip" href="#main">Skip to workspace</a>
    <aside className="sidebar" onKeyDown={e=>{
      if(e.key==='Escape' && expanded){setExpanded(false);menu.current.focus();}
    }}>
      <a href="/models" className="brand"><img width="30" height="30" src={import.meta.env.BASE_URL+'mark.svg'} alt=""/>RetailOps</a>
      <button className="mobile-menu" ref={menu} aria-controls="workspace-nav workflows" aria-expanded={expanded}
        onClick={()=>setExpanded(!expanded)}>{expanded?<X size={17}/>:<Menu size={17}/>}Menu</button>
      <nav id="workspace-nav" aria-label="Workspace"><span className="nav-label">Workspace</span>{nav.map(item)}
        {reports.length>0 && <span className="nav-label">Reports</span>}{reports.map(item)}
      </nav>
      <details id="workflows" className="more-workflows"><summary>Existing workflows</summary>
        <a href="/retail?workspace=unified">Retail operations &amp; decisions</a>
        <a href="/employee-work?workspace=unified">Teams &amp; projects</a>
        <a href="/management?workspace=unified">Business records</a>
        <a href="/datasets?workspace=unified">Source records</a>
        {cookie && document.cookie.includes('retailops_csrf=') && <a href="/login?sessions">Account security</a>}
      </details>
      <div className="sidebar-foot"><strong>Local workspace</strong><br/>Actions require review</div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <span className="crumb">{report?'Reports':'Workspace'}<ChevronRight size={14}/><strong>{label}</strong></span>
        <span className="role-name">{role}
          {options?.target_role && role.toLowerCase()!==options.role.toLowerCase() && ' · '+title(options.role)}
        </span>
        {tab!=='briefing' && options && <label className="client-switch">{tab==='workforce'?'Scope':'Client'}
          <select aria-label="Client" value={company?'company':client} onChange={e=>changeClient(e.target.value)}>
            {tab==='workforce' && options.role==='ADMIN' && <option value="company">Entire company</option>}
            {options.clients.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
          </select></label>}
        <button onClick={end}><LogOut size={16}/>{cookie?'Sign out':'Disconnect'}</button>
      </header>
      <main id="main" tabIndex={-1}>
        {!report && <div className="page-heading"><h1>{label}</h1>
          {tab==='briefing' && reports.length>0 && <button onClick={()=>choose(reports[0][0])}>Explore {reports[0][1].toLowerCase()} <ArrowUpRight size={16}/></button>}
        </div>}
        <div hidden={tab!=='briefing'}><Briefing api={api}/></div>
        {tab!=='briefing' && !client && <p>No clients are available for this account. An administrator must assign access.</p>}
        {client && <div hidden={tab!=='analysis'}><Analysis key={client} api={api} options={options} client={client}/></div>}
        {tab==='inbox' && client && <Inbox key={client} api={api} options={options} client={client}/>}
        {report && <React.Suspense fallback={<p role="status">Loading report tools…</p>}>
          <Dashboard key={tab+(company?'company':client)} section={tab} label={label} api={api} options={options} client={company?'company':client}/>
        </React.Suspense>}
      </main>
      <footer>RetailOps · Decisions require human review. Reports and the assistant use a separate dated snapshot.</footer>
    </div>
  </div></MotionConfig>;
}

function App() {
  const [real,setReal] = useState(false);
  const [connection,setConnection] = useState(null), [token,setToken] = useState(''), [notice,setNotice] = useState(''), [checking,setChecking] = useState(true), [retryLogout,setRetryLogout] = useState(false);
  const [cookieMode,setCookieMode] = useState(true);
  const apiRef = useRef(null);
  const expire = useCallback(()=>{apiRef.current?.close();apiRef.current=null;setConnection(null);setToken('');setNotice('Your session ended. Sign in or reconnect to continue.');},[]);
  const connect = useCallback((value,cookie)=>{apiRef.current?.close();const api=createApi(value,expire);apiRef.current=api;setConnection({api,cookie});setToken('');setNotice('');},[expire]);
  useEffect(()=>{
    let live=true;
    fetch('/api/auth/session',{cache:'no-store'}).then(async r=>{
      if (r.status===401) {if(live)setNotice('Sign in to open your workspace.');return;}
      const data=await r.json();
      if (!live) return;
      setReal(data.source==='REAL');
      if (data.enabled) connect('',true);
      else if (data.enabled===false) setCookieMode(false);
    }).catch(()=>{if(live)setNotice('Could not check your session. Reconnect or sign in.');})
      .finally(()=>{if(live)setChecking(false);});
    return ()=>{live=false;apiRef.current?.close();};
  },[connect]);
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
  return <main className="studio">
    <opening-story/>
    <div className="access"><div className="entry" id="access" tabIndex={-1}>
      <h1>Your operations workspace.</h1>
      <p>{real?'Real store ledger · Connect with your assigned access token.':'See yesterday’s stock checks, review the evidence and decide what to reorder.'}</p>
      {notice && <p role="status">{notice}</p>}
      {retryLogout && <button onClick={logoutCookie}>Retry sign-out</button>}
      {checking ? <p role="status">Checking your session…</p> : <>
        {cookieMode && <a className="primary" href="/login">Sign in</a>}
        <details open={!cookieMode}>
          <summary>Connect with a local access token</summary>
          <form onSubmit={e=>{e.preventDefault();if(token.trim())connect(token.trim(),false);}}>
            <label htmlFor="local-token">Access token</label>
            <input id="local-token" type="password" autoComplete="off" value={token}
              onChange={e=>setToken(e.target.value)} required/>
            <button className="primary">Connect workspace</button>
            <small>Kept in memory for this tab only.</small>
          </form>
        </details>
      </>}
    </div></div>
  </main>;
}

createRoot(document.getElementById('root')).render(<App/>);
