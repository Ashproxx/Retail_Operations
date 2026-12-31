import React, {useState} from 'react';
import {ArrowUpRight} from 'lucide-react';
import {
  Area, Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis
} from 'recharts';
import {display, title} from './api';

const day = value => new Date(value).toLocaleDateString('en-GB',{day:'numeric',month:'short',timeZone:'UTC'});
const compact = new Intl.NumberFormat('en-IN',{notation:'compact',maximumFractionDigits:1});
const types = {
  sales:['Net sales','Net units','Returns'],
  inventory:['Units on hand','Out of stock'],
  workforce:['Capacity','People available'],
  projects:['Tasks','Staffing hours'],
  clients:['By priority','By status']
};
const headings = {
  sales:'Daily trend', inventory:'Stock by location', workforce:'Next seven days',
  projects:'Project comparison', clients:'Support volume'
};
const rankLabels = {
  sales:'Top days', inventory:'Largest stock counts', workforce:'Busiest days',
  projects:'Most blockers', clients:'Overdue first'
};
const currency = new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'});
const number = (n,rupees) => n==null?'Unknown':rupees?currency.format(n):display(n);
const sum = (rows,key) => rows.some(r=>r[key]==null)?null:rows.reduce((n,r)=>n+r[key],0);
function group(rows,key,measure) {
  const groups = new Map();
  for(const row of rows) {
    const name = row[key] ?? 'Unknown';
    if(!groups.has(name)) groups.set(name,[]);
    groups.get(name).push(row);
  }
  return Array.from(groups,([name,list])=>({name:title(name),...measure(list)}));
}

function series(section,rows,selected) {
  switch(section) {
    case 'sales': {
      const key = ['revenue_paise','units','returns'][selected];
      const value = n => n==null?null:selected===0?n/100:n;
      const points = rows.map(row=>({name:day(row.day),prior:day(row.prior_day),
        current:value(row[key]), comparison:value(row['prior_'+key])}));
      return [points,'Selected period','Prior period',r=>value(r[key]),r=>day(r.day)];
    }
    case 'inventory': {
      const points=group(rows,'location',list=>({
        current:selected?(list.some(r=>r.on_hand==null)?null:list.filter(r=>r.on_hand===0).length):sum(list,'on_hand')
      })).map(p=>({...p,name:p.name.split(' ')[0]==='Shared'?'Warehouse':p.name.split(' ')[0]+' store'}));
      return [points,selected?'Stockouts':'Units',null,r=>r.on_hand,r=>r.sku+' · '+r.location.split(' ')[0]];
    }
    case 'workforce': {
      const points=rows.map(r=>({name:day(r.date),current:selected?r.available_people:r.capacity_hours,
        comparison:selected?null:r.assigned_capacity_hours}));
      return [points,selected?'Available':'Capacity (h)',selected?null:'Assigned (h)',r=>r.assigned_capacity_hours,r=>day(r.date)];
    }
    case 'projects': {
      const points=rows.map(r=>({name:r.name,current:selected?r.required_weekly_hours:r.task_count,
        comparison:selected?r.next_7_day_assigned_capacity:r.blocked_count}));
      return [points,selected?'Required':'Tasks',selected?'Assigned':'Blocked',r=>r.blocked_count,r=>r.name];
    }
    case 'clients': {
      const points=group(rows,selected?'status':'recorded_priority',list=>({
        current:list.length,comparison:list.filter(r=>r.status!=='resolved' && r.days_until_sla!=null && r.days_until_sla<0).length
      }));
      return [points,'Tickets','Overdue',null,r=>r.id];
    }
  }
}

function ChartTip({active,payload,rupees,compare,labels}) {
  const point=payload?.[0]?.payload;
  if(!active || !point) return null;
  return <div className="chart-tip">
    <strong>{point.name}</strong>
    <div>{labels[0]} <b>{number(point.current,rupees)}</b></div>
    {compare && <div>{point.prior||labels[1]} <b>{number(point.comparison,rupees)}</b></div>}
  </div>;
}

export default function ReportChart({data,open}) {
  const {rows,filters:{section}}=data;
  const [selected,setSelected]=useState(0), [show,setShow]=useState(true);
  const [points,primary,other,score,label] = series(section,rows,selected);
  const sales = section==='sales', rupees=sales && selected===0;
  const compare = other && show;
  const ticket=section==='clients';
  const ranked = ticket ? rows.filter(r=>r.status!=='resolved' && r.days_until_sla!=null && r.days_until_sla<0)
    .sort((a,b)=>a.days_until_sla-b.days_until_sla) :
    rows.filter(r=>score(r)!=null).sort((a,b)=>score(b)-score(a));
  const axis = {axisLine:false,tickLine:false,tick:{fill:'#a8a9af',fontSize:11}};
  const plotTitle = headings[section]+' · '+types[section][selected];
  return <div className="visuals">
    <section className="panel chart-panel" aria-labelledby="plot-title">
      <div className="row-head">
        <h2 id="plot-title">{headings[section]}</h2>
        <select aria-label="Chart measure" value={selected} onChange={e=>setSelected(Number(e.target.value))}>
          {types[section].map((name,i)=><option key={name} value={i}>{name}</option>)}
        </select>
      </div>
      <div className="chart-legend"><span>{primary}</span>
        {other && <button aria-pressed={show} onClick={()=>setShow(!show)}
          aria-label={'Compare with '+other.toLowerCase()}>{other}</button>}
      </div>
      <div className="chart-plot">
        <ResponsiveContainer width="100%" height="100%" minWidth={0}>
          <ComposedChart data={points} accessibilityLayer title={plotTitle} aria-label={plotTitle}
             margin={{top:12,right:19,bottom:4,left:0}} barCategoryGap="32%" barGap={4}>
            <defs><linearGradient id="sales-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor="#e6ecf6" stopOpacity=".28"/>
              <stop offset="100%" stopColor="#e6ecf6" stopOpacity=".01"/>
            </linearGradient></defs>
            <CartesianGrid vertical={false} strokeDasharray="3 4" stroke="#36373b"/>
            <XAxis {...axis} dataKey="name" tickMargin={11} minTickGap={22} interval="preserveStartEnd"/>
            <YAxis {...axis} width={58} tickMargin={9} tickFormatter={n=>(rupees?'₹':'')+compact.format(n)}/>
            <Tooltip cursor={sales?{stroke:'#85868a',strokeDasharray:'4 4'}:{fill:'#ffffff08'}}
              isAnimationActive={false} content={<ChartTip rupees={rupees} compare={compare} labels={[primary,other]}/>}/>
            {sales ? <Area dataKey="current" name={primary} stroke="#f5f6f8" fill="url(#sales-fill)"
              strokeWidth={2.2} type="linear" dot={points.length<=7} isAnimationActive={false}/> :
              <Bar dataKey="current" name={primary} fill="#dee0e4" maxBarSize={48} radius={[4,4,0,0]} isAnimationActive={false}/>}
            {compare && (sales ? <Line dataKey="comparison" name={other} type="linear" stroke="#969ba5"
              strokeDasharray="5 5" dot={points.length===1} strokeWidth={1.6} isAnimationActive={false}/> :
              <Bar dataKey="comparison" name={other} fill="#747885" maxBarSize={48} radius={[4,4,0,0]} isAnimationActive={false}/>)}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <table className="sr-only"><caption>{plotTitle}</caption>
        <thead><tr><th>Group</th><th>{primary}</th>{compare && <th>{other}</th>}</tr></thead>
        <tbody>{points.map(p=><tr key={p.name}><th>{p.name}</th><td>{number(p.current,rupees)}</td>
          {compare && <td>{p.prior} {number(p.comparison,rupees)}</td>}</tr>)}</tbody>
      </table>
    </section>
    <section className="panel ranking"><h2>{rankLabels[section]}</h2>
      <small>{sales?types.sales[selected]:{inventory:'On-hand units',workforce:'Assigned hours',projects:'Blocked tasks',clients:'Open tickets · days late'}[section]}</small>
      {!ranked.length && <p className="muted">{ticket?'No overdue tickets with a recorded deadline.':'No recorded values.'}</p>}
      {ranked.slice(0,5).map((r,i)=><button key={i} onClick={()=>open(r)}>
        <span className="index">{String(i+1).padStart(2,'0')}</span>
        <span>{label(r)}</span><b>{ticket?-r.days_until_sla:number(score(r),rupees)}</b><ArrowUpRight size={14}/>
      </button>)}
    </section>
  </div>;
}
