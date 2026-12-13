import {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {validateView, type ObservationView, type TruthView} from '../../../../shared/contracts/session_v1';

const audience = 'observation' as const;
function Panel(){
  const [token,setToken]=useState('');
  const [active,setActive]=useState('');
  const [view,setView]=useState<ObservationView|TruthView|null>(null);
  const [error,setError]=useState('');
  const [detail,setDetail]=useState<unknown>(null);
  const [actor,setActor]=useState('observer');
  async function page(kind:string){try{const r=await fetch(`/api/v1/observation/${kind}?limit=10`,{headers:{'X-Reflux-Token':active}});if(!r.ok)throw new Error(await r.text());setDetail(await r.json())}catch(e){setError(String(e))}}
  async function probe(){if(!view||!view.session.run_id)return;const s=view.session;const cmd={schema_version:1,command_id:crypto.randomUUID(),issuer_id:actor,target_id:'simulator',command_type:'PROBE',issued_ms:Date.now(),ttl_ms:10000,payload:{},session_id:s.session_id,run_id:s.run_id,map_id:s.map_id,map_revision:s.map_revision,map_hash:s.map_hash,geometry_hash:s.geometry_hash};try{const r=await fetch('/api/v1/command',{method:'POST',headers:{'X-Reflux-Token':active,'Content-Type':'application/json'},body:JSON.stringify(cmd)});if(!r.ok)throw new Error(await r.text());setDetail(await r.json())}catch(e){setError(String(e))}}
  useEffect(()=>{
    if(!active)return;
    let current=true;
    const socket=new WebSocket(`${location.protocol==='https:'?'wss:':'ws:'}//${location.host}/ws/session`);
    socket.onopen=()=>socket.send(JSON.stringify({token:active}));
    socket.onmessage=(event)=>{if(current){try{setView(validateView(JSON.parse(event.data),audience));setError('')}catch(e){setError(String(e))}}};
    socket.onerror=()=>{if(current)setError('Không kết nối được kernel')};
    socket.onclose=()=>{if(current){setView(null);setError('Kết nối đã đóng')}};
    return()=>{current=false;socket.close()};
  },[active]);
  async function act(action:string){
    try{const response=await fetch(`/api/v1/session/${action}`,{method:'POST',headers:{'X-Reflux-Token':active}});
      if(!response.ok)throw new Error(await response.text());setError('');}
    catch(e){setError(String(e))}
  }
  return <main style={{maxWidth:1000,margin:'40px auto',fontFamily:'system-ui',padding:20}}>
    <h1>ReFlux · Command Center</h1><p>Kiểm tra kết nối Foundation S1-A3 · Không phải giao diện phát hành S1.</p>
    <label>Token phiên <input type="password" value={token} onChange={e=>setToken(e.target.value)} autoComplete="off"/></label>{' '}
    <button onClick={()=>{setView(null);setDetail(null);setActive(token)}}>Kết nối</button>{' '}<button onClick={()=>{setActive('');setView(null)}}>Ngắt</button>
    {error&&<p role="alert">{error}</p>}
    {view&&<><h2>{view.session.map_id} · {view.session.status}</h2>
      <p>Session: {view.session.session_id} · Run: {view.session.run_id??'—'}</p><p>Tick: {view.session.tick} · {(view.session.simulation_ms/1000).toFixed(1)} s</p>
      {'traffic' in view&&<p>Phương tiện: {view.traffic?.vehicles.length??0} · Tín hiệu: {view.traffic?.signals.length??0}</p>}
      {false&&<div>{['start','pause','resume','step','reset','stop'].map(a=><button key={a} onClick={()=>void act(a)} style={{marginRight:8}}>{a}</button>)}</div>}
      <p>Quan sát: {view.observation.status}</p><pre style={{maxHeight:260,overflow:'auto'}}>{JSON.stringify(view.observation,null,2)}</pre>
      <div>{['stations','devices','traffic','relations','clusters','boundaries','adjacency'].map(k=><button key={k} onClick={()=>void page(k)}>{k}</button>)}</div>
      <label>Actor <input value={actor} onChange={e=>setActor(e.target.value)}/></label><button onClick={()=>void probe()}>Kiểm tra lệnh PROBE</button>
      <pre style={{maxHeight:320,overflow:'auto'}}>{JSON.stringify(detail,null,2)}</pre><pre>{JSON.stringify(view.events.slice(-5),null,2)}</pre></>}
  </main>
}
createRoot(document.getElementById('root')!).render(<Panel/>);
