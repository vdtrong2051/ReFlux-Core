import {R5Review} from './r5_review';
import {useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {api,control} from './api';
import {UrbanView,Manifest} from './viewer';
import './theme.css';
import {R1Review} from './r1_review';
type MapRow={key:string;label:string;events:string[];profiles:string[]};
const labels:Record<string,string>={NEW:'Chưa chạy',RUNNING:'Đang mô phỏng',PAUSED:'Đã tạm dừng',STOPPED:'Đã kết thúc',FAILED:'Lỗi mô phỏng'};
const profiles:Record<string,string>={low:'Thấp điểm',normal:'Bình thường',peak:'Cao điểm',saturated:'Lưu lượng lớn'};
const events:Record<string,string>={urban:'Ùn tắc đô thị',construction:'Thi công',diff:'DIFF — hạn chế giao thông',flood:'Ngập lụt',highway:'Sự cố cao tốc'};
const layerNames:Record<string,string>={roads:'Đường bộ',markings:'Vạch đường',structures:'Cầu và kết cấu',buildings:'Công trình',vegetation:'Cây xanh',green:'Công viên',water:'Mặt nước',terrain:'Mặt đất / mái hầm',infrastructure:'Hạ tầng đường',vehicles:'Phương tiện',signals:'Đèn tín hiệu'};
function App(){
 const el=useRef<HTMLDivElement>(null),view=useRef<UrbanView|null>(null);
 const [maps,setMaps]=useState<MapRow[]>([]),[map,setMap]=useState('m01'),[profile,setProfile]=useState('normal'),[event,setEvent]=useState(''),[arm,setArm]=useState('event');
 const [state,setState]=useState<any>({status:'NEW',tick:0,vehicle_count:0}),[frame,setFrame]=useState<any>(null);
 const [busy,setBusy]=useState(true),[ready,setReady]=useState(false),[connected,setConnected]=useState(false),[error,setError]=useState(''),[note,setNote]=useState('Đang chuẩn bị bản đồ…');
 const [fps,setFps]=useState(0),[tiles,setTiles]=useState(0),[selected,setSelected]=useState<any>(null),[quality,setQuality]=useState('Balanced');
 const [left,setLeft]=useState(true),[right,setRight]=useState(true),[presentation,setPresentation]=useState(false),[review,setReview]=useState(new URLSearchParams(location.search).has('review')),[help,setHelp]=useState(false);
 const [layers,setLayers]=useState<Record<string,boolean>>(Object.fromEntries(Object.keys(layerNames).map(k=>[k,true])));
 const reviewOnly=new URLSearchParams(location.search).has('review');
 const active=state.status==='RUNNING'||state.status==='PAUSED';
 const selectedMap=maps.find(x=>x.key===map);
 async function choose(k:string,p:string,e:string,a:string,changeMap:boolean){
  setBusy(true);setError('');setNote('Đang chuẩn bị '+k.toUpperCase()+'…');if(changeMap){setReady(false);setFrame(null);setSelected(null)}
  try{
   if(changeMap){const m=await api<Manifest>('/api/v1/maps/'+k+'/manifest');await view.current!.open(m)}
   const result=await control('select',{map:k,profile:p,event:e,arm:a});setState(result);
   const h=await api('/api/v1/simulation/heads');if(h.map===k)view.current?.setHeads(h.heads);
   setMap(k);setProfile(p);setEvent(e);setArm(a);setSelected(null);setReady(true);setNote('Sẵn sàng · '+k.toUpperCase());
  }catch(e){setError(String(e));setNote('Không thể chuẩn bị bản đồ');setReady(false)}finally{setBusy(false)}
 }
 async function run(action:string){
  if(busy||reviewOnly)return;
  if((action==='reset'||action==='stop')&&active&&!window.confirm(action==='reset'?'Đặt lại phiên mô phỏng?':'Kết thúc phiên mô phỏng?'))return;
  setBusy(true);setError('');
  try{setState(await control(action));if(action==='stop')view.current?.frame(null);setNote('Đã thực hiện '+action)}
  catch(e){setError(String(e))}finally{setBusy(false)}
 }
 useEffect(()=>{
  if(!el.current)return;
  let disposed=false,ws:WebSocket|null=null,retry:number|undefined;
  try{view.current=new UrbanView(el.current,setSelected,(f,t)=>{setFps(f);setTiles(t)},setError)}catch(e){setError('Không khởi tạo được Cesium: '+String(e));setBusy(false);return}
  const connect=()=>{if(disposed)return;ws=new WebSocket((location.protocol==='https:'?'wss:':'ws:')+'//'+location.host+'/ws/simulation');
   ws.onopen=()=>setConnected(true);ws.onmessage=m=>{try{const d=JSON.parse(m.data);setState(d.state);setFrame(d.frame);view.current?.frame(d.frame,d.state.status);if(d.error)setError(d.error)}catch(e){setError(String(e))}};
   ws.onclose=()=>{setConnected(false);if(!disposed)retry=window.setTimeout(connect,1500)};
   ws.onerror=()=>ws?.close();
  };connect();
  api<MapRow[]>('/api/v1/maps').then(m=>{if(disposed)return;setMaps(m);return choose('m01','normal','','event',true)}).catch(e=>{setError(String(e));setBusy(false)});
  const key=(e:KeyboardEvent)=>{if(['INPUT','SELECT','TEXTAREA','BUTTON'].includes((e.target as HTMLElement)?.tagName))return;if(e.key==='Home'){e.preventDefault();view.current?.camera('overview')}if(e.key==='Escape'){setPresentation(false);setSelected(null)}if(e.key==='f'||e.key==='F'){const id=view.current?.selected?.id;if(id)view.current?.follow(id)}};
  window.addEventListener('keydown',key);
  return()=>{disposed=true;ws?.close();clearTimeout(retry);window.removeEventListener('keydown',key);view.current?.destroy();view.current=null}
 },[]);
 useEffect(()=>{(window as any).__reflux={ready,busy,map,state,tiles,fps,frame,error,get environmentState(){return view.current?.environmentState},get renderReady(){return view.current?.mapReady},get detailReady(){return view.current?.detailReady()},get sceneModels(){return view.current?.sceneModels.length??0},get landmarks(){return view.current?.manifest?.landmarks??[]},camera:(mode:string)=>view.current?.camera(mode),landmark:(kind:string,index:number,cutaway:boolean)=>view.current?.landmark(kind,index,cutaway),layer:(name:string,on:boolean)=>view.current?.setLayer(name,on),get loadedRoads(){const v=view.current;return v?.manifest?.tiles.filter(t=>(t.layer==="roads"||t.layer==="overview")&&v.loaded.has(t.path)).length??0}}},[ready,busy,map,state,tiles,fps,frame,error]);
 function toggle(k:string,on:boolean){setLayers(x=>({...x,[k]:on}));view.current?.setLayer(k,on)}
 const camera=(mode:string)=>view.current?.camera(mode);
 return <main className={'workspace '+(presentation?'presentation':'')}>
  <header><div className="brand"><strong>ReFlux</strong><span>/ Mô phỏng đô thị</span></div><div className="spacer"/><button onClick={()=>setHelp(true)}>Trợ giúp</button>{reviewOnly&&<span>Chế độ kiểm tra — không chạy SUMO</span>}<button onClick={()=>setReview(!review)} disabled={active||reviewOnly}>{review?'Về mô phỏng':'Kiểm tra bản đồ'}</button><button onClick={()=>setPresentation(!presentation)}>{presentation?'Thoát trình diễn':'Trình diễn'}</button></header>
  <div className="toolbar">
   <label>Bản đồ<select aria-label="Bản đồ" value={map} disabled={busy||active} onChange={e=>void choose(e.target.value,profile,'','event',true)}>{maps.map(m=><option key={m.key} value={m.key}>{m.key.toUpperCase()} · {m.label}</option>)}</select></label>
   <label>Lưu lượng<select aria-label="Lưu lượng" value={profile} disabled={busy||active||!!event||reviewOnly} onChange={e=>void choose(map,e.target.value,event,arm,false)}>{Object.entries(profiles).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
   <label>Sự kiện<select aria-label="Sự kiện" value={event} disabled={busy||active||reviewOnly} onChange={e=>void choose(map,profile,e.target.value,arm,false)}><option value="">Không có</option>{selectedMap?.events.map(e=><option key={e} value={e}>{events[e]??e}</option>)}</select></label>
   {event&&<label>Đối chứng<select aria-label="Đối chứng" value={arm} disabled={busy||active} onChange={e=>void choose(map,profile,event,e.target.value,false)}><option value="event">Có sự kiện</option><option value="b0">Đối chứng</option></select></label>}
   <div className="actions"><button className="primary" disabled={busy||!ready||active||review||!connected} onClick={()=>void run('start')}>Bắt đầu</button><button disabled={busy||!active} onClick={()=>void run(state.status==='PAUSED'?'resume':'pause')}>{state.status==='PAUSED'?'Tiếp tục':'Tạm dừng'}</button><button disabled={busy||!ready||state.status==='NEW'||review} onClick={()=>void run('reset')}>Đặt lại</button><button disabled={busy||!active} onClick={()=>void run('stop')}>Kết thúc</button></div>
  </div>
  <div className={'feedback '+(error?'error':'')} role="status">{error||note}{event&&' · Sự kiện sử dụng demand riêng, không theo mức lưu lượng đã chọn'}</div>
  <div className="content">
   {left&&!presentation&&<aside className="left"><h2>Không gian</h2><h3>Góc nhìn</h3><div className="stack">{[['overview','Toàn cảnh'],['2d','Bản đồ từ trên'],['3d','Góc nhìn 3D'],['road','Mặt đường'],['detail','Cận công trình'],['side','Góc bên'],['top-detail','Từ trên (cận)']].map(([k,v])=><button key={k} onClick={()=>camera(k)}>{v}</button>)}</div><hr/><h2>Lớp hiển thị</h2>{Object.entries(layerNames).map(([k,v])=><label className="check" key={k}><input type="checkbox" checked={layers[k]} onChange={e=>toggle(k,e.target.checked)}/>{v}</label>)}<hr/><h3>Chất lượng cảnh quan</h3><select aria-label="Chất lượng" value={quality} onChange={e=>{setQuality(e.target.value);view.current?.setQuality(e.target.value)}}><option>Performance</option><option>Balanced</option><option>Presentation</option></select><p className="hint">Cuộn: thu phóng<br/>Kéo chuột: điều hướng<br/>Home: toàn cảnh<br/>F: theo dõi · Esc: thoát</p></aside>}
   <section className="view"><div className="viewbar"><button onClick={()=>setLeft(!left)}>Lớp hiển thị</button><button onClick={()=>setRight(!right)}>Thông tin</button><div className="spacer"/><button aria-label="Thu nhỏ" onClick={()=>view.current?.zoom(-.2)}>−</button><button aria-label="Phóng to" onClick={()=>view.current?.zoom(.2)}>+</button><button onClick={()=>camera('overview')}>Toàn cảnh</button></div><div className="canvas" ref={el}/>{busy&&<div className="loading">Đang tải dữ liệu…</div>}</section>
   {right&&!presentation&&<aside className="right"><h2>Phiên mô phỏng</h2><dl><dt>Trạng thái</dt><dd>{labels[state.status]??state.status}</dd><dt>Thời gian</dt><dd>{((frame?.simulation_ms??0)/1000).toFixed(1)} s</dd><dt>Phương tiện</dt><dd>{state.vehicle_count??0}</dd><dt>Kịch bản</dt><dd>{events[event]??'Thông thường'}</dd></dl><hr/><h2>Đối tượng đã chọn</h2>{selected?<dl><dt>ID</dt><dd>{selected.id}</dd><dt>Loại</dt><dd>{selected.type??'Đèn tín hiệu'}</dd>{selected.speed!==undefined&&<><dt>Vận tốc</dt><dd>{(selected.speed*3.6).toFixed(1)} km/h</dd><dt>Làn</dt><dd>{selected.lane}</dd></>}</dl>:<p className="hint">Nhấp vào xe hoặc đèn tín hiệu.</p>}<div className="stack"><button disabled={!selected?.speed&&selected?.speed!==0} onClick={()=>view.current?.follow(selected.id)}>Theo dõi phương tiện</button><button disabled={!selected} onClick={()=>{setSelected(null);camera('overview')}}>Bỏ chọn</button></div><hr/><h2>Hiệu năng</h2><dl><dt>FPS</dt><dd>{active?fps:'—'}</dd><dt>SUMO step</dt><dd>{Number(state.step_wall_ms??0).toFixed(1)} ms</dd><dt>Ô không gian</dt><dd>{tiles}</dd></dl>{frame?.event&&<><hr/><h2>Sự kiện</h2><pre>{JSON.stringify(frame.event,null,2)}</pre></>}</aside>}
  </div>
  <footer><span className={connected?'connected':'disconnected'}>● {connected?'Đã kết nối':'Mất kết nối'}</span><span>SUMO 1.28.0</span><span>{map.toUpperCase()} · {selectedMap?.label??''}</span><div className="spacer"/><span>© OpenStreetMap contributors · ODbL</span></footer>
  {help&&<div className="modal" role="dialog" aria-modal="true"><div><h2>Hướng dẫn sử dụng</h2><p>Chọn bản đồ, lưu lượng và sự kiện rồi Bắt đầu. Kiểm tra bản đồ không khởi động SUMO. Nhấp vào phương tiện để xem thông tin. Kết thúc phiên trước khi đổi bản đồ.</p><button className="primary" onClick={()=>setHelp(false)}>Đóng</button></div></div>}
 </main>
}
createRoot(document.getElementById('root')!).render(new URLSearchParams(location.search).has('r5')?<R5Review/>:new URLSearchParams(location.search).has('r1')?<R1Review/>:<App/>);
