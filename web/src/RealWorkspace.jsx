import React, {useEffect, useRef, useState} from 'react';
import {title} from './api';

export default function RealWorkspace({api, options, end}) {
  const [client,setClient] = useState(options.clients[0]?.id || '');
  const [store,setStore] = useState(''), [sku,setSku] = useState('');
  const [kind,setKind] = useState('sale'), [quantity,setQuantity] = useState('1');
  const [txn,setTxn] = useState(''), [receipt,setReceipt] = useState('');
  const [message,setMessage] = useState(''), [answer,setAnswer] = useState(null);
  const [error,setError] = useState(''), [busy,setBusy] = useState(false);
  const [balances,setBalances] = useState([]);
  const version = useRef(0), lock = useRef(false);
  const selected = {client_id:client,location_id:store,sku_id:sku || null};
  const ask = question => api('supervisor/chat',{...selected,session_id:'real-workspace',message:question});
  const stores = options.locations.filter(s=>s.client_id===client);
  const products = options.skus.filter(s=>s.client_id===client);

  useEffect(()=>{setReceipt('');},[client,store,sku]);
  useEffect(()=>{
    let alive=true, running=false;
    setAnswer(null); setBalances([]); setError('');
    async function refresh() {
      if (!store || running || lock.current || document.hidden) return;
      running=true;
      const current=version.current;
      try {
        const figures=[await ask(options.inventory && options.sales?'stock and sales':options.inventory?'stock':'sales')];
        if(alive && current===version.current){
          setBalances(figures);
          setAnswer(previous=>previous && figures.some(f=>f.as_of>previous.as_of) ? null : previous);
        }
      } catch {
        if(alive && current===version.current){setBalances([]);setAnswer(null);}
      } finally {running=false;}
    }
    refresh();
    const timer=setInterval(refresh,15000);
    return ()=>{alive=false;clearInterval(timer);};
  },[client,store,sku,receipt]);

  async function submit(event,write) {
    event.preventDefault();
    if (lock.current || !store) return;
    lock.current=true; version.current++; setBusy(true); setError(''); setAnswer(null);
    try {
      if(write) {
        const data=await api('stock/entries',{...selected,kind,quantity:Number(quantity),txn_id:txn.trim()});
        setBalances([]);
        setReceipt((data.status==='duplicate'?'Duplicate ignored':'Recorded')+' · '+txn+' · '+data.as_of);
        setTxn('');
      } else {
        setAnswer(await ask(message.trim()));
      }
    } catch(e) {setError(e.message);}
    finally {lock.current=false;setBusy(false);}
  }

  return <div className="workspace">
    <header className="topbar"><strong>RetailOps · Real store ledger</strong><button onClick={end}>Disconnect</button></header>
    <main id="main">
      <div className="page-heading"><h1>Store operations</h1><p>{title(options.role)} · Recorded units since import · All times in UTC</p></div>
      {!client ? <p>No stores are assigned to your account.</p> : <>
        <div className="scope-bar">
          <label>Client<select aria-label="Client" disabled={busy} value={client} onChange={e=>{setClient(e.target.value);setStore('');setSku('');}}>
            {options.clients.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
          <label>Store<select aria-label="Store" disabled={busy} value={store} onChange={e=>setStore(e.target.value)}>
            <option value="">Choose a store</option>{stores.map(s=><option key={s.id} value={s.id}>{s.name} · {s.id}</option>)}</select></label>
          <label>Product<select aria-label="Product" disabled={busy} value={sku} onChange={e=>setSku(e.target.value)}>
            <option value="">All products</option>{products.map(s=><option key={s.id} value={s.id}>{s.name} · {s.id}</option>)}</select></label>
        </div>
        {error && <p className="error" role="alert">{error}</p>}
        {store && <>
          <section><h2>Latest figures</h2>
            {balances.length ? balances.map((r,i)=><p className="source-note" key={i}>{r.answer}</p>) : <p>Waiting for current figures…</p>}
          </section>
          <section><h2>Ask the assistant</h2>
            <p>Ask about current stock or recorded sales units{options.weather?' or the configured weather forecast':''}. Use the selectors above to change scope.</p>
            <form className="form-row" onSubmit={e=>submit(e,false)}>
              <label>Question<input required maxLength={4000} value={message} onChange={e=>setMessage(e.target.value)} placeholder="How many units sold?"/></label>
              <button className="primary" disabled={busy || !message.trim()}>Ask</button>
            </form>
            {answer && <p className="answer-summary" role="status">{answer.answer}</p>}
          </section>
          {options.write && <section><h2>Record a movement</h2>
            <p>Choose one product. Use the same transaction ID when retrying an entry.</p>
            <form className="form-row" onSubmit={e=>submit(e,true)}>
              <label>Movement<select aria-label="Movement" disabled={busy} value={kind} onChange={e=>setKind(e.target.value)}>
                <option value="sale">Sale</option><option value="return">Return</option><option value="restock">Restock</option>
              </select></label>
              <label>Units<input required disabled={busy} type="number" min="1" max="1000000000" step="1" value={quantity} onChange={e=>setQuantity(e.target.value)}/></label>
              <label>Transaction ID<input required disabled={busy} maxLength={128} value={txn} onChange={e=>setTxn(e.target.value)}/></label>
              <button className="primary" disabled={busy || !sku || !txn.trim()}>Record {kind}</button>
            </form>
            {receipt && <p role="status">{receipt}</p>}
          </section>}
        </>}
      </>}
    </main>
  </div>;
}
