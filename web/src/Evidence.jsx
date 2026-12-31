import React from 'react';
import {motion, useReducedMotion} from 'motion/react';
import {display, title} from './api';

export function Sources({refs = [], sources = {}}) {
  if (!refs.length) return null;
  return <details className="sources"><summary>View evidence ({refs.length})</summary>
    <ul>{refs.map(ref => <li key={ref}><strong>{ref}</strong><p>{sources[ref]?.description || 'Evidence unavailable'}</p><small>{sources[ref]?.record_ids?.join(' · ')}</small></li>)}</ul>
  </details>;
}

export function Specialist({name, result, requested = []}) {
  const preferred = {inventory:['on_hand','catalog_skus','missing_stock_cells','reorder_point'],employees:['roster_count','next_7_day_assigned_capacity','actual_utilisation'],projects:['project_count','portfolio_rag','rag','capacity_gap','velocity'],clients:['open_tickets','overdue_tickets']}[name] || [];
  const metrics = Object.entries(result.metrics);
  const highlighted = metrics.filter(([key]) => requested.includes(name + '.' + key));
  const headings = metrics.filter(([key]) => preferred.includes(key) && !requested.includes(name + '.' + key));
  const measurement = ([key, metric]) => <div key={key}><dt>{title(key)}</dt><dd>{display(metric.value)} <small>{metric.unit}</small><Sources refs={metric.sources} sources={result.sources}/></dd></div>;
  return <section className="specialist">
    <div className="flex items-center justify-between gap-4 flex-wrap"><h3>{title(name)}</h3><span className="tag">{title(result.status)}</span></div>
    <p>{result.summary}</p><Sources refs={result.summary_sources} sources={result.sources}/>
    {highlighted.length > 0 && <dl className="metrics" aria-label="Requested measurements">{highlighted.map(measurement)}</dl>}
    {headings.length > 0 && <dl className="metrics">{headings.map(measurement)}</dl>}
    <details><summary>All measurements ({metrics.length})</summary><dl className="metrics">{metrics.map(measurement)}</dl></details>
    {result.alerts.length > 0 && <><h4>Needs attention</h4><ul>{result.alerts.map((a,i) => <li key={i}>{a.message}<Sources refs={a.sources} sources={result.sources}/></li>)}</ul></>}
    {result.recommendations.length > 0 && <details><summary>Suggested next steps ({result.recommendations.length})</summary><ul>{result.recommendations.map((a,i) => <li key={i}>{a.message}<Sources refs={a.sources} sources={result.sources}/></li>)}</ul></details>}
    <details><summary>Records and limitations</summary>
      <ul>{result.limitations.map((l,i) => <li key={i}>{l}</li>)}</ul>
      {result.rows.map((row,i) => <div className="record" key={i}><h4>{title(row.kind)}</h4><dl>{Object.entries(row.fields).map(([k,v]) => <div key={k}><dt>{title(k)}</dt><dd>{display(v)}</dd></div>)}</dl><Sources refs={row.sources} sources={result.sources}/></div>)}
      <small>Snapshot {result.as_of} · {result.source} · {result.snapshot_fingerprint}</small>
    </details>
  </section>;
}

export function Answer({answer}) {
  const reduced = useReducedMotion();
  const velocities = answer.claims.filter(c => c.id.startsWith('projects.velocity.'));
  const details = answer.claims.filter(c => c.id.startsWith('projects.detail.'));
  const focus = answer.claims.filter(c => ['inventory.lead_explanation','projects.lead_explanation','clients.ticket_status'].includes(c.id));
  return <div className="answer-layout">
    <div className="min-w-0">{Object.keys(answer.results).length ? <><p className="answer-summary">{title(answer.status)} · Evidence from {Object.keys(answer.results).length} authorized readers. Review the findings below.</p><details><summary>Full cited report</summary><p className="prose">{answer.answer}</p></details></> : <p className="answer-summary">{answer.answer}</p>}
      {focus.map(c => <section key={c.id} aria-label="Requested finding">
        <h3>{c.id === 'clients.ticket_status' ? 'Ticket status' : c.id.startsWith('projects.') ? 'Project task lead time' : 'Supplier lead time'}</h3>
        <p>{c.text}</p><Sources refs={c.sources} sources={answer.sources}/>
      </section>)}
      {details.length > 0 && <section aria-label="Project findings">
        <h3>Project findings</h3>
        {details.map(c => <div key={c.id}><p>{c.text}</p><Sources refs={c.sources} sources={answer.sources}/></div>)}
      </section>}
      {velocities.length > 0 && <section aria-label="Sprint velocity by project">
        <h3>Sprint velocity by project</h3>
        <p className="muted">Each team estimates points on its own scale.</p>
        {velocities.map(c => <div key={c.id}><p>{c.text}</p><Sources refs={c.sources} sources={answer.sources}/></div>)}
      </section>}
      {answer.claims.filter(c => c.id === 'clients.weekly_report').map(c => <section key={c.id}><h3>Weekly report</h3><p className="prose">{c.text}</p><Sources refs={c.sources} sources={answer.sources}/></section>)}
      {answer.claims.filter(c => c.kind === 'cross_agent').map(c => <section key={c.id}><h3>Across the teams</h3><p>{c.text}</p><Sources refs={c.sources} sources={answer.sources}/></section>)}
      {Object.entries(answer.results).map(([name,result]) => <Specialist key={name} name={name} result={result} requested={answer.view?.extra_metrics}/>)}
      {answer.warnings.length > 0 && <details open><summary>Limits of this answer</summary><ul>{answer.warnings.map((w,i) => <li key={i}>{w}</li>)}</ul></details>}
    </div>
    <aside className="execution" aria-label="Execution details"><h3>How this answer was made</h3>
      <p>{answer.routing === 'local_model' ? 'Local model routing' : answer.routing === 'local_rules_fallback' ? 'Local rules fallback' : 'Local rules routing'}</p>
      {answer.routing === 'local_model' && answer.routing_model && <p className="tag">{answer.routing_model}</p>}
      <ol className="check-log">{answer.steps.map((s,index) => <motion.li key={s.agent}
          initial={reduced?false:{opacity:.65,x:5}} animate={{opacity:1,x:0}}
          transition={{duration:.24,delay:index*.05,ease:'easeOut'}}><strong>{title(s.agent)}</strong><span>{title(s.status)} · {display(s.elapsed_ms)} ms{s.cached ? ' · Cached, scope rechecked' : ''}</span></motion.li>)}</ol>
      {!answer.steps.length && <p>No specialist was run.</p>}
      {answer.view && answer.claims.length > 0 && <p className="verified-claims">
        {answer.claims.length} {answer.claims.length === 1 ? 'claim' : 'claims'} checked against the authorized snapshot.
      </p>}
      <details className="timing"><summary>Run details · {display(answer.elapsed_ms)} ms</summary>
      <dl><div><dt>Total time</dt><dd>{display(answer.elapsed_ms)} ms</dd></div><div><dt>Routing time</dt><dd>{display(answer.routing_ms)} ms</dd></div><div><dt>Model tokens in / out</dt><dd>{answer.input_tokens ?? 'Not measured'} / {answer.output_tokens ?? 'Not measured'}</dd></div><div><dt>Cost</dt><dd>{answer.cost ?? 'Not measured'}</dd></div></dl>
      <small>Request {answer.request_id}</small></details>
      <p>No operational changes made.</p>
    </aside>
  </div>;
}
