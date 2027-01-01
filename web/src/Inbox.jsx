import React, {useEffect, useRef, useState} from 'react';
import {title} from './api';
import {Specialist} from './Evidence';

const base = 'specialists/clients/drafts';
const historyPageSize = 10;
const deliveryLabel = data => ({not_sent:'Not sent',local:'Local outbox',sending:'Sending · verify before retrying',uncertain:'Delivery uncertain · check Gmail',sent:'Sent'}[data.delivery_status] || 'Unknown');

export default function Inbox({api, options, client}) {
  const [page,setPage] = useState(null), [item,setItem] = useState(null), [history,setHistory] = useState(null);
  const [error,setError] = useState(''), [activity,setActivity] = useState(''), [stale,setStale] = useState(false);
  const [project,setProject] = useState(''), [tone,setTone] = useState('neutral'), [reason,setReason] = useState('');
  const [recipient,setRecipient] = useState('');
  const [edit,setEdit] = useState(null);
  const generation = useRef(0), receipt = useRef(null), alive = useRef(true), lock = useRef(false);
  const projects = options.projects.filter(p => p.client_id === client);
  const busy = Boolean(activity);
  useEffect(() => {
    alive.current = true; load();
    return () => {alive.current = false; generation.current++;};
  }, []);
  useEffect(() => {
    if (!edit) return;
    const warn = e => {e.preventDefault(); e.returnValue = '';};
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [Boolean(edit)]);

  function begin(message) {
    if (lock.current) return null;
    lock.current = true;
    setError(''); setActivity(message);
    return ++generation.current;
  }
  const current = version => alive.current && version === generation.current;
  function finish(version) {
    lock.current = false;
    if (current(version)) setActivity('');
  }
  function showItem(data) {
    setItem(data); setHistory(null); setReason(''); setEdit(null); setStale(false);
    receipt.current = null;
  }
  async function load(cursor) {
    if (edit) return;
    const version = begin('Loading saved drafts…');
    if (version === null) return;
    setItem(null); setHistory(null); setStale(false);
    try {
      const query = '?client_id=' + encodeURIComponent(client) + '&limit=10' +
        (cursor ? '&before=' + cursor.before + '&snapshot=' + cursor.snapshot : '');
      const data = await api(base + query);
      if (current(version)) setPage(data);
    } catch(e) {if (current(version)) setError(e.message);}
    finally {finish(version);}
  }
  async function open(id) {
    const version = begin('Loading the saved draft…');
    if (version === null) return;
    try {
      const data = await api(base + '/' + id);
      if (current(version)) showItem(data);
    } catch(e) {if (current(version)) setError(e.message);}
    finally {finish(version);}
  }
  async function mutate(path, body, method='POST') {
    const version = begin('Saving the draft…');
    if (version === null) return;
    const signature = JSON.stringify([method,path,body]);
    if (receipt.current?.signature !== signature) receipt.current = {signature,id:crypto.randomUUID()};
    try {
      const data = await api(path, {...body,operation_id:receipt.current.id}, method);
      if (current(version)) showItem(data);
    } catch(e) {
      if (current(version)) {
        if (e.status === 409) setStale(true);
        setError(e.message + (e.status === 409
          ? ' Reload the saved draft before continuing.'
          : ' Retry the unchanged action to confirm it, or reload the saved draft. Saved actions are not duplicated.'));
      }
    } finally {finish(version);}
  }
  async function readHistory() {
    const version = begin('Loading revision history…');
    if (version === null) return;
    // Keep the review bound to the displayed version, even when newer revisions arrive.
    const ceiling = item.version, previous = history?.items || [];
    const after = previous.at(-1)?.version || 0;
    try {
      const data = await api(base+'/'+item.id+'/history?limit='+historyPageSize+'&after='+after);
      if (current(version)) {
        const additions = data.items.filter(row => row.version > after && row.version <= ceiling);
        if (!additions.length && after < ceiling) throw new Error('Revision history could not be completed. Retry this page or reload the saved draft.');
        setHistory({items:[...previous,...additions],total:ceiling});
        if (data.total > ceiling) setStale(true);
      }
    } catch(e) {if (current(version)) setError(e.message);}
    finally {finish(version);}
  }

  const own = item?.data.created_by === options.principal_id;
  const canEdit = own && options.inbox.create && item?.data.status === 'pending';
  const approved = item?.data.status==='approved' && ['not_sent','local'].includes(item.data.delivery_status);
  const reopen = approved && own && options.inbox.create;
  return <section aria-labelledby="inbox-title">
    <div className="section-heading"><div><h2 id="inbox-title">Review before sending</h2><p>Check the saved text, recipient and evidence. Approval alone never sends a message.</p></div><button onClick={() => load()} disabled={busy || Boolean(edit)}>Refresh inbox</button></div>
    {options.inbox.create && <details><summary>Create an evidence-backed weekly draft</summary><form className="form-row" onSubmit={e => {e.preventDefault(); if (!edit) mutate(base,{recipient:recipient.trim()||null,query:{client_id:client,project_id:project,mode:'weekly_report',tone}});}}>
      <label>Project<select aria-label="Project" required value={project} onChange={e=>setProject(e.target.value)} disabled={busy || Boolean(edit)}><option value="">Choose a project</option>{projects.map(p=><option key={p.id} value={p.id}>{p.name} · {p.id}</option>)}</select></label>
      <label>Recipient (optional)<input type="email" autoComplete="off" maxLength={254} value={recipient} onChange={e=>setRecipient(e.target.value)} disabled={busy || Boolean(edit)}/></label>
      <label>Tone<select aria-label="Tone" value={tone} onChange={e=>setTone(e.target.value)} disabled={busy || Boolean(edit)}>{['neutral','warm','formal'].map(t=><option key={t} value={t}>{title(t)}</option>)}</select></label>
      <button className="primary" disabled={busy || Boolean(edit) || !project}>Save unsent draft</button></form></details>}
    {error && <p role="alert" className="error">{error}</p>}
    {busy && <p role="status">{activity}</p>}
    {item ? <article className="draft">
      <div className="flex gap-3 flex-wrap"><button onClick={()=>load()} disabled={busy || Boolean(edit)}>Back to inbox</button><button onClick={()=>open(item.id)} disabled={busy}>Reload saved draft</button></div>
      <h3>{item.data.subject}</h3><p className="muted">Version {item.version} · {title(item.data.status)} · {deliveryLabel(item.data)}</p>
      <p>Synthetic · Data as of {item.data.evidence.as_of} · Recipient {item.data.recipient || 'unassigned'}</p>
      {item.data.reviewed_at && <p>Decision by {item.data.reviewed_by} · {item.data.reviewed_at}</p>}
      {approved && options.inbox.review && item.data.reviewed_by===options.principal_id && <div>
        {item.data.delivery_status==='not_sent' && <button disabled={busy || stale} onClick={()=>mutate(base+'/'+item.id+'/dispatch',{expected_version:item.version,delivery:'local'})}>Keep in local outbox</button>}
        {options.email_enabled && item.data.recipient ? <button disabled={busy || stale} onClick={()=>{if(window.confirm('Send this approved synthetic message to '+item.data.recipient+' via Gmail?'))mutate(base+'/'+item.id+'/dispatch',{expected_version:item.version,delivery:'gmail'});}}>Send approved version via Gmail</button> : <p>Delivery requires an approved recipient and enabled Gmail settings. This draft stays local.</p>}
      </div>}
      {stale && <p role="status" className="error">This draft has changed. Reload the saved draft before editing or reviewing. Reloading discards unsaved edits.</p>}
      {item.data.human_edited && <p className="muted">Author-edited text. Saved evidence is unchanged; check the statements against it.</p>}
      <section className="draft-trail" aria-label="Draft checks">
        <div><strong>Source records</strong><span>{Object.keys(item.data.evidence.sources || {}).length} saved references</span></div>
        <div><strong>Text</strong><span>{item.data.human_edited?'Edited by author':'Generated draft'}</span></div>
        <div><strong>Review</strong><span>{stale?'Reload required':item.data.status==='pending'?(own?'Awaiting another reviewer':'Awaiting review'):title(item.data.status)}</span></div>
      </section>
      <p className="prose draft-copy">{item.data.body}</p><p>{item.data.reviewer_notes}</p>
      <details><summary>Saved evidence</summary><Specialist name="clients" result={item.data.evidence}/></details>
      {(canEdit || reopen) && !edit && <button disabled={busy || stale} onClick={()=>{setEdit({recipient:item.data.recipient || '',subject:item.data.subject,body:item.data.body,reason:''}); setReason('');}}>{reopen?'Revise and cancel approval':'Edit draft'}</button>}
      {edit && <form className="draft-editor" aria-label="Edit saved draft" onSubmit={e=>{e.preventDefault(); if (!stale) mutate(base+'/'+item.id,{expected_version:item.version,recipient:edit.recipient.trim()||null,reopen:!!reopen,subject:edit.subject.trim(),body:edit.body.trim(),reason:edit.reason.trim()},'PATCH');}}>
        <h4>Edit version {item.version}</h4><p id="edit-help">Changes stay here until saved. Reloading, cancelling or switching workspaces discards unsaved text. A save creates a new revision and keeps the original evidence.</p>
        {edit.recipient && edit.body.includes('DRAFT — SYNTHETIC — NOT SENT') && <p role="status">Remove the draft marker and internal review instructions before requesting delivery. The email subject will retain the synthetic date.</p>}
        <label>Draft recipient<input type="email" maxLength={254} value={edit.recipient} disabled={busy} onChange={e=>setEdit({...edit,recipient:e.target.value})}/></label>
        <label>Draft subject<input autoFocus aria-label="Draft subject" aria-describedby="edit-help" required maxLength={200} value={edit.subject} disabled={busy} onChange={e=>setEdit({...edit,subject:e.target.value})}/></label>
        <label>Draft body<textarea aria-label="Draft body" rows={10} required maxLength={10000} value={edit.body} disabled={busy} onChange={e=>setEdit({...edit,body:e.target.value})}/></label>
        <label>Edit reason<textarea aria-label="Edit reason" rows={2} required maxLength={1000} value={edit.reason} disabled={busy} onChange={e=>setEdit({...edit,reason:e.target.value})}/></label>
        <div className="flex gap-3 flex-wrap"><button className="primary" disabled={busy || stale || !edit.subject.trim() || !edit.body.trim() || !edit.reason.trim()}>Save new revision</button><button type="button" disabled={busy} onClick={()=>{setEdit(null); setError('');}}>Cancel edits</button></div>
      </form>}
      {!edit && item.data.status==='pending' && (canEdit || options.inbox.review && !own) && <form onSubmit={e=>e.preventDefault()} className="review-form"><label>Reason<textarea aria-label="Reason" value={reason} maxLength={1000} onChange={e=>setReason(e.target.value)} disabled={busy || stale}/></label><div className="flex gap-3 flex-wrap">
        {(own ? ['withdrawn'] : ['approved','rejected']).map(decision=><button key={decision} disabled={busy || stale || !reason.trim()} onClick={()=>mutate(base+'/'+item.id+'/review',{expected_version:item.version,decision,reason:reason.trim()})}>{decision==='approved'?'Approve this version':decision==='rejected'?'Reject this version':'Withdraw draft'}</button>)}</div><small>{own?'A different authorized reviewer must approve your draft.':'Your decision applies only to the version shown above.'}</small></form>}
      {!history && <button disabled={busy} onClick={readHistory}>Load revision history</button>}
      {history && <div className="revision-history"><h4>Revision history through version {history.total}</h4><p>{history.items.length} of {history.total} revisions loaded.</p><ol>{history.items.map(row=><li key={row.version}><strong>Version {row.version} · {title(row.snapshot.record.data.status)}</strong><p>{row.reason}</p><small>{row.actor} · {row.at}</small><details><summary>Text at version {row.version}</summary><p>Recipient {row.snapshot.record.data.recipient || 'unassigned'} · {deliveryLabel(row.snapshot.record.data)}</p><p>{row.snapshot.record.data.subject}</p><p className="prose">{row.snapshot.record.data.body}</p></details></li>)}</ol>
        {history.items.at(-1)?.version < history.total && <button disabled={busy} onClick={readHistory}>Load more revisions</button>}
      </div>}
    </article> : page && !busy && <><p className="muted">{page.total} saved drafts in this list snapshot</p>{!page.items.length && <p>No drafts recorded for this client. Analysis alone does not create a draft.</p>}<ul className="draft-list">{page.items.map(d=><li key={d.id}><button disabled={busy} onClick={()=>open(d.id)}><span>{d.data.subject}</span><small>{title(d.data.status)} · Version {d.version} · {deliveryLabel(d.data)}</small></button></li>)}</ul><div className="flex gap-3"><button onClick={()=>load()} disabled={busy}>Newest drafts</button><button onClick={()=>load({before:page.next_before,snapshot:page.snapshot})} disabled={busy || page.next_before==null}>Older drafts</button></div></>}
  </section>;
}

