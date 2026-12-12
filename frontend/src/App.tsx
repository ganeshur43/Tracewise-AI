import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { LineChart, Line, ResponsiveContainer, XAxis, YAxis, Tooltip, BarChart, Bar, CartesianGrid } from 'recharts'
import { ReactFlow, Background, Controls, MarkerType, type Node, type Edge } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useStore } from './store'
import { api, API_BASE } from './api'

const nav = ['Overview','Scenario Lab','Dependency Graph','Incidents','Analytics','Service Monitoring','History']
const serviceNames = ['gateway','user','product','order','inventory','payment','database']

function Card({title,children,className=''}:{title?:string;children:ReactNode;className?:string}){
  return <motion.section initial={{opacity:0,y:8}} animate={{opacity:1,y:0}} transition={{duration:.2}} className={`card ${className}`}>{title&&<h2 className="card-title">{title}</h2>}<div>{children}</div></motion.section>
}

function Badge({tone,children}:{tone:'healthy'|'warning'|'critical';children:ReactNode}){
  const icons={healthy:'●',warning:'▲',critical:'!'}
  return <span className={`badge ${tone}`}><span aria-hidden="true">{icons[tone]} </span>{children}</span>
}

function AnimatedNumber({value}:{value:number}){return <motion.span key={value} initial={{opacity:.5,y:-3}} animate={{opacity:1,y:0}}>{value.toLocaleString()}</motion.span>}

function AppShell(){
  const {theme,setTheme,connected,logout}=useStore()
  const [page,setPage]=useState('Overview')
  useEffect(()=>{api<any[]>('/api/incidents').then(rows=>useStore.setState({incidents:rows,currentIncident:rows[0]||null})).catch(()=>{})},[])
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">TW</span><span>TraceWise AI</span></div>
      <nav aria-label="Primary navigation">{nav.map(item=>{const active=page===item;return <button key={item} className={active?'nav-active':''} onClick={()=>setPage(item)}>{item}</button>})}</nav>
      <Badge tone="healthy">Simulated telemetry</Badge>
    </aside>
    <main className="main"><header className="topbar"><div><strong>{page}</strong><div className="muted">Synthetic microservice simulator</div></div><div className="top-actions"><Badge tone={connected==='connected'?'healthy':connected==='connecting'?'warning':'critical'}>{connected==='connected'?'Live':connected==='connecting'?'Connecting':'Offline'}</Badge><button className="icon-button" onClick={()=>setTheme(theme==='dark'?'light':'dark')} aria-label="Toggle theme">{theme==='dark'?'☀':'☾'}</button><button className="icon-button" onClick={logout} title="Sign out">↪</button></div></header>
      <div className="content"><AnimatePresence mode="wait"><motion.div key={page} initial={{opacity:0}} animate={{opacity:1}} exit={{opacity:0}}>{({
        'Overview':<Overview/>, 'Scenario Lab':<ScenarioLab/>, 'Dependency Graph':<DependencyGraph/>,
        'Incidents':<Incidents/>, 'Analytics':<Analytics/>,
        'Service Monitoring':<ServiceMonitoring/>, 'History':<History/> 
      } as Record<string,ReactNode>)[page]}</motion.div></AnimatePresence></div>
    </main>
  </div>
}

function Overview(){
  const {history,services,incidents,alerts}=useStore()
  const latest=history.at(-1)?.services || services
  const gateway=latest.gateway || {}
  const active=incidents.filter(i=>i.status!=='resolved').length
  const chart=history.slice(-60).map(h=>({tick:h.tick,p95:Math.round(h.services.gateway?.p95||0),err:Number(h.services.gateway?.err||0)*100}))
  return <div className="grid overview-grid">
    <Card title="System health"><div className="kpi"><AnimatedNumber value={active?68:96}/><span>/100</span></div><Badge tone={active?'warning':'healthy'}>{active?'Degraded':'Healthy'}</Badge></Card>
    <Card title="Active incidents"><div className="kpi"><AnimatedNumber value={active}/></div><span className="muted">Synthetic alerts</span></Card>
    <Card title="Gateway throughput"><div className="kpi"><AnimatedNumber value={Math.round(gateway.rps||0)}/><span> req/s</span></div></Card>
    <Card title="Gateway p95"><div className="kpi"><AnimatedNumber value={Math.round(gateway.p95||0)}/><span> ms</span></div></Card>
    <Card title="Gateway live latency" className="span-2"><div className="chart"><ResponsiveContainer><LineChart data={chart}><XAxis dataKey="tick" hide/><YAxis/><Tooltip/><Line type="monotone" dataKey="p95" stroke="#6D8EFF" dot={false} isAnimationActive={false}/></LineChart></ResponsiveContainer></div></Card>
    <Card title="Live alert feed" className="span-2"><div className="feed">{alerts.length?alerts.slice(-8).reverse().map((a,i)=><div className="feed-row" key={i}><Badge tone="warning">Alert</Badge><span>t={a.tick}s</span><span>{a.affected.join(', ')}</span></div>):<span className="muted">No alerts in the current session.</span>}</div></Card>
  </div>
}

function ScenarioLab(){
  const [fault,setFault]=useState('payment_latency'); const [seed,setSeed]=useState(7); const [burst,setBurst]=useState(false); const [severity,setSeverity]=useState(0.8)
  const {history,truth,alerts,currentIncident,setConnected,onEvent,token}=useStore(); const [status,setStatus]=useState('stopped')
  const faults=['payment_latency','db_pool_exhaustion','cpu_saturation','memory_pressure','http_500','network_delay','service_unavailable']
  const chart=history.slice(-120).map(h=>({tick:h.tick,p95:Math.round(h.services.payment?.p95||0),cpu:Number(h.services.payment?.cpu||0)*100}))
  useEffect(()=>{if(!token)return;const ws=new WebSocket(`${API_BASE.replace('http','ws')}/ws/tracewise?token=${encodeURIComponent(token)}`);setConnected('connecting');ws.onopen=()=>setConnected('connected');ws.onclose=()=>setConnected('disconnected');ws.onmessage=(m)=>onEvent(JSON.parse(m.data));return()=>ws.close()},[token,onEvent,setConnected])
  const start=async()=>{await api('/api/scenarios/start',{method:'POST',body:JSON.stringify({fault,seed,burst,severity,tick_interval:import.meta.env.DEV?0.05:1})});setStatus('running')}
  const stop=async()=>{await api('/api/scenarios/stop',{method:'POST'});setStatus('stopped')}
  return <div className="grid lab-grid"><Card title="Fault injection" className="controls"><label>Fault<select value={fault} onChange={e=>setFault(e.target.value)}>{faults.map(f=><option key={f}>{f}</option>)}</select></label><label>Seed<input type="number" value={seed} onChange={e=>setSeed(Number(e.target.value))}/></label><label>Severity <strong>{severity.toFixed(2)}</strong><input type="range" min="0.15" max="1" step="0.05" value={severity} onChange={e=>setSeverity(Number(e.target.value))}/></label><label className="check"><input type="checkbox" checked={burst} onChange={e=>setBurst(e.target.checked)} /> Traffic burst</label><div className="button-row"><button className="primary" onClick={start}>Start scenario</button><button className="secondary" onClick={stop}>Stop</button></div><Badge tone={status==='running'?'healthy':'warning'}>{status==='running'?'Running':'Stopped'}</Badge></Card>
    <Card title="Payment service — live telemetry" className="span-2"><div className="chart"><ResponsiveContainer><LineChart data={chart}><CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="tick"/><YAxis/><Tooltip/><Line type="monotone" dataKey="p95" stroke="#FB7185" dot={false} isAnimationActive={false}/><Line type="monotone" dataKey="cpu" stroke="#6D8EFF" dot={false} isAnimationActive={false}/></LineChart></ResponsiveContainer></div></Card>
    <Card title="Truth & detection timeline" className="span-3"><div className="timeline"><div className="truth-marker" style={{left:`${truth?.start?Math.min(100,truth.start/6):0}%`}}>Injected fault</div>{alerts.map((a,i)=><div className="alert-marker" key={i} style={{left:`${Math.min(100,a.tick/6)}%`}}>Alert t={a.tick}</div>)}</div>{truth&&alerts[0]&&<div className="detection-delay"><Badge tone="warning">Detection delay</Badge><strong>{Math.max(0,alerts[0].tick-(truth.start||0))} s</strong></div>}<p className="muted">Ground truth is shown separately and never used by detectors.</p></Card>
    {currentIncident&&<Card title="Latest suspected root cause" className="span-3"><div className="suspect"><strong>#{1} {currentIncident.suspects[0]?.service}</strong><Badge tone="critical">Heuristic suspect</Badge><p>{currentIncident.suspects[0]?.caveat}</p></div></Card>}
  </div>
}

function DependencyGraph(){
  const {currentIncident}=useStore(); const top=currentIncident?.suspects[0]?.service
  const pos:Record<string,[number,number]>={gateway:[250,40],user:[80,150],product:[210,150],order:[340,150],inventory:[290,280],payment:[420,280],database:[350,410]}
  const nodes:Node[]=serviceNames.map((service)=>({id:service,position:{x:pos[service][0],y:pos[service][1]},data:{label:<div><strong>{service}</strong><br/><span>{Math.round(useStore.getState().services[service]?.p95||0)} ms</span></div>},style:{border:service===top?'3px solid #FB7185':currentIncident?.affected.includes(service)?'2px solid #FBBF24':'1px solid #34D399',borderRadius:12,background:'#111827',color:'#fff',padding:10,width:120}}))
  const edges:Edge[]=[['gateway','user'],['gateway','product'],['gateway','order'],['order','inventory'],['order','payment'],['inventory','database'],['payment','database'],['product','database'],['user','database']].map(([source,target])=>({id:`${source}-${target}`,source,target,animated:true,markerEnd:{type:MarkerType.ArrowClosed},style:{stroke:'#6D8EFF'}}))
  return <Card title="Dependency graph"><div className="flow"><ReactFlow nodes={nodes} edges={edges} fitView><Background/><Controls/></ReactFlow></div></Card>
}

function Incidents(){
  const {incidents}=useStore(); const [selected,setSelected]=useState(incidents[0]?.id||'')
  const incident=incidents.find(i=>i.id===selected)||incidents[0]
  useEffect(()=>{if(!selected&&incidents[0])setSelected(incidents[0].id)},[incidents,selected])
  const transition=async(action:'ack'|'resolve')=>{if(!incident)return;const updated=await api<any>(`/api/incidents/${incident.id}/${action}`,{method:'POST'});useStore.setState(s=>({incidents:s.incidents.map(i=>i.id===updated.id?{...i,status:updated.status}:i)}))}
  return <div className="grid incidents-grid"><Card title="Incidents"><div className="incident-list">{incidents.length?incidents.map(i=><button className={i.id===selected?'incident-row selected':'incident-row'} key={i.id} onClick={()=>setSelected(i.id)}><Badge tone={i.severity==='critical'?'critical':'warning'}>{i.severity}</Badge><strong>{i.id.slice(0,12)}</strong><span className="muted">t={i.detected_at}s · {i.status}</span></button>):<div className="empty">Start a scenario to create an incident.</div>}</div></Card>
  {incident&&<Card title="Root-cause analysis" className="span-2"><div className="button-row"><button className="secondary" onClick={()=>transition('ack')}>Acknowledge</button><button className="secondary" onClick={()=>transition('resolve')}>Resolve</button></div><p className="caveat">Heuristic ranking, not causal proof.</p>{incident.suspects.map((s,rank)=><div className="suspect" key={s.service}><strong>#{rank+1} {s.service}</strong><span>score {s.score.toFixed(2)}</span><div className="bars">{Object.entries(s.components).map(([k,v])=><div className="bar-row" key={k}><span>{k}</span><div className="bar"><motion.div initial={{width:0}} animate={{width:`${v*100}%`}} /></div><span>{v.toFixed(2)}</span></div>)}</div><ul>{s.evidence.map((e,i)=><li key={i}>{e}</li>)}</ul><details><summary>Next steps</summary><ul>{s.next_steps.map(n=><li key={n}>{n}</li>)}</ul></details>{s.evidence_id&&<span className="muted">Evidence {s.evidence_id}</span>}</div>)}</Card>}</div>
}

function Analytics(){
  const [benchmark,setBenchmark]=useState<any>(null);const [error,setError]=useState('')
  useEffect(()=>{api<any>('/api/benchmark').then(setBenchmark).catch(e=>setError(String(e)))},[])
  if(error)return <div className="error-state">{error}</div>
  if(!benchmark)return <div className="skeleton">Loading real benchmark results…</div>
  const detectors=Object.entries<any>(benchmark.detection).map(([name,v])=>({name,precision:v.precision,recall:v.recall,f1:v.f1,fpr:v.false_positive_rate}))
  const rca=Object.entries<any>(benchmark.root_cause).map(([name,v])=>({name,top1:v.top1*100,top3:v.top3*100}))
  const faults=Object.entries<any>(benchmark.root_cause_per_fault).map(([name,v])=>({name,top1:Math.round(v.top1/v.n*100),top3:Math.round(v.top3/v.n*100)}))
  return <div className="grid"><Card title="Detector comparison" className="span-2"><div className="chart"><ResponsiveContainer><BarChart data={detectors}><CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="name"/><YAxis/><Tooltip/><Bar dataKey="f1" fill="#6D8EFF"/></BarChart></ResponsiveContainer></div></Card><Card title="Root-cause ranking"><div className="chart"><ResponsiveContainer><BarChart data={rca}><XAxis dataKey="name" hide/><YAxis/><Tooltip/><Bar dataKey="top1" fill="#34D399"/><Bar dataKey="top3" fill="#FBBF24"/></BarChart></ResponsiveContainer></div></Card><Card title="Per-fault top-1 / top-3" className="span-3"><div className="fault-table">{faults.map(f=><div className="fault-row" key={f.name}><span>{f.name}</span><strong>{f.top1}%</strong><span>{f.top3}% top-3</span></div>)}</div><p className="muted">Synthetic telemetry: {benchmark.test_fault_scenarios} held-out faults. Small test set; differences of a few points are noise.</p></Card></div>
}

function ServiceMonitoring(){
  const {services}=useStore()
  return <div className="grid">{serviceNames.map(name=>{const m=services[name]||{};return <Card title={name} key={name}><div className="fault-row"><span>p95</span><strong>{Math.round(Number(m.p95||0))} ms</strong><span>CPU {Math.round(Number(m.cpu||0)*100)}%</span></div><div className="fault-row"><span>Error</span><strong>{((Number(m.err||0))*100).toFixed(2)}%</strong><span>Mem {Math.round(Number(m.mem||0)*100)}%</span></div></Card>})}</div>
}

function History(){
  const {incidents}=useStore()
  return <Card title="Incident history"><div className="incident-list">{incidents.length?incidents.map(i=><div className="incident-row" key={i.id}><Badge tone={i.severity==='critical'?'critical':'warning'}>{i.severity}</Badge><strong>{i.id.slice(0,12)}</strong><span className="muted">t={i.detected_at}s · {i.status}</span></div>):<div className="empty">No persisted incidents loaded in this session.</div>}</div></Card>
}

function Login(){
  const {setAuth}=useStore();const [username,setUsername]=useState('');const [password,setPassword]=useState('');const [error,setError]=useState('')
  const submit=async(e:FormEvent)=>{e.preventDefault();try{const r=await api<any>('/api/auth/login',{method:'POST',body:JSON.stringify({username,password})});setAuth(r.access_token,{username:r.username,role:r.role})}catch(e){setError('Invalid credentials')}}
  return <div className="login"><Card title="TraceWise AI"><Badge tone="healthy">Simulated telemetry</Badge><form onSubmit={submit}><label>Username<input autoComplete="username" value={username} onChange={e=>setUsername(e.target.value)} /></label><label>Password<input type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)} /></label>{error&&<div className="error-state" role="alert">{error}</div>}<button className="primary" type="submit">Sign in</button></form></Card></div>
}

export default function App(){const {token,theme,setTheme}=useStore();useEffect(()=>{setTheme(theme)},[theme,setTheme]);return token?<AppShell/>:<Login/>}
