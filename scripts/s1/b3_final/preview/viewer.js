const C=window.Cesium;
const $=id=>document.getElementById(id);
const colors={roads:'#51575c',junctions:'#51575c',markings:'#f0efe2',structures:'#b1b0a8',terrain:'#aeb69a',buildings:'#d7cfc1',water:'#74a7bb',green:'#8caa75',overview_roads:'#555c61',overview_terrain:'#aeb69a'};
const groups={roads:'roads',junctions:'roads',markings:'markings',structures:'structures',terrain:'terrain',buildings:'buildings',water:'water',green:'green',overview_roads:'roads',overview_terrain:'terrain'};
const labels={roads:'Mặt đường / nút giao',markings:'Vạch kẻ / stopline',structures:'Cầu / hầm',terrain:'Địa hình',buildings:'Công trình',water:'Mặt nước',green:'Cây xanh',signals:'Tín hiệu mô hình',vehicles:'Phương tiện'};
const enabled=Object.fromEntries(Object.keys(labels).map(k=>[k,true]));
const state={ready:false,error:null,manifest:null,loaded:new Map(),wanted:new Set(),serial:0,focus:null,mode:'overview',frames:0,vehicles:new Map(),vegetation:new Map(),signals:[],lastPose:[],pending:0,locked:false};
const errors=[];
function fail(e){const text=String(e?.stack||e);errors.push(text);state.error=text;$('status').textContent='Lỗi: '+String(e?.message||e);}
window.addEventListener('unhandledrejection',e=>fail(e.reason));
const viewer=new C.Viewer('scene',{animation:false,timeline:false,baseLayer:false,baseLayerPicker:false,geocoder:false,homeButton:false,sceneModePicker:false,navigationHelpButton:false,fullscreenButton:false,infoBox:false,selectionIndicator:false,terrainProvider:new C.EllipsoidTerrainProvider(),requestRenderMode:true,maximumRenderTimeChange:Infinity,contextOptions:{webgl:{preserveDrawingBuffer:true}}});
viewer.scene.globe.show=false;
viewer.scene.fog.enabled=false;
viewer.clock.currentTime=C.JulianDate.fromIso8601('2026-12-13T05:00:00Z');
viewer.clock.shouldAnimate=false;
if(viewer.scene.skyBox)viewer.scene.skyBox.show=false;
if(viewer.scene.skyAtmosphere)viewer.scene.skyAtmosphere.show=false;
if(viewer.scene.sun)viewer.scene.sun.show=false;
if(viewer.scene.moon)viewer.scene.moon.show=false;
viewer.scene.backgroundColor=C.Color.fromCssColorString('#b9cbd7');
viewer.scene.screenSpaceCameraController.minimumZoomDistance=1.5;
viewer.scene.screenSpaceCameraController.maximumZoomDistance=35000;
viewer.scene.screenSpaceCameraController.enableRotate=true;
viewer.scene.screenSpaceCameraController.enableTranslate=true;
viewer.scene.screenSpaceCameraController.enableZoom=true;
viewer.scene.screenSpaceCameraController.enableTilt=true;
viewer.scene.renderError.addEventListener((s,e)=>fail(e));
viewer.scene.postRender.addEventListener(()=>state.frames++);
const primitives=viewer.scene.primitives.add(new C.PrimitiveCollection());
const vegetation=viewer.entities;
const cart=p=>C.Cartesian3.fromDegrees(p[0],p[1],p[2]||0);
const asset={passenger:'/assets/car-kit/Models/GLB format/sedan.glb',motorcycle:'/assets/visual_v2/scooter.glb',bus:'/assets/visual_v2/bus.glb',truck:'/assets/visual_v2/truck.glb'};
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const transportRetries=[];
class LocalHTTPError extends Error{constructor(url,status){super(`${url}: HTTP ${status}`);this.status=status;}}
async function fetchLocal(url,body,serial=null){
 for(let attempt=0;attempt<4;attempt++){
  if(serial!==null&&serial!==state.serial)return null;
  const ctl=new AbortController(),timer=setTimeout(()=>ctl.abort(),20000);
  try{
   const response=await fetch(url,{signal:ctl.signal});
   if(!response.ok)throw new LocalHTTPError(url,response.status);
   return await response[body]();
  }catch(e){
   if(serial!==null&&serial!==state.serial)return null;
   const transient=e instanceof TypeError||e?.name==='AbortError'||[408,429,500,502,503,504].includes(e?.status);
   if(!transient||attempt===3)throw e;
   transportRetries.push({url,attempt:attempt+1,message:String(e)});
  }finally{clearTimeout(timer);}
  await delay(200*2**attempt);
 }
 throw Error('Unreachable transport state');
}
async function fetchJson(url){return fetchLocal(url,'json');}
function desired(focus,range,overview){
 const p=cart(focus);
 const tiles=state.manifest.tiles.filter(t=>overview?t.layer.startsWith('overview_'):!t.layer.startsWith('overview_'));
 if(overview)return tiles;
 const radius=Math.max(350,Math.min(1500,range*1.35));
 return tiles.filter(t=>C.Cartesian3.distance(new C.Cartesian3(...t.origin),p)-t.radius<=radius);
}
async function loadTile(t,serial){
 const b=await fetchLocal('/scene/'+t.path,'arrayBuffer',serial);
 if(b===null||serial!==state.serial)return;
 const h=new DataView(b);const n=h.getUint32(0,true),i=h.getUint32(4,true);
 if(!n||i%3||b.byteLength!==8+n*12+i*4||i/3!==t.triangles)throw Error('Tile format '+t.path);
 const pos=new Float64Array(new Float32Array(b,8,n*3));
 const ind=new Uint32Array(b,8+n*12,i);
 const geom=new C.Geometry({attributes:{position:new C.GeometryAttribute({componentDatatype:C.ComponentDatatype.DOUBLE,componentsPerAttribute:3,values:pos})},indices:ind,primitiveType:C.PrimitiveType.TRIANGLES,boundingSphere:new C.BoundingSphere(C.Cartesian3.ZERO,t.radius)});
 // The tiles use ECEF-relative coordinates; modelMatrix is a translation only.
 const shaded=t.layer==='buildings'||t.layer==='structures';
 if(shaded)C.GeometryPipeline.computeNormal(geom);
 const appearance=new C.PerInstanceColorAppearance({flat:!shaded,closed:false,translucent:false,faceForward:true});
 const p=new C.Primitive({geometryInstances:new C.GeometryInstance({geometry:geom,attributes:{color:C.ColorGeometryInstanceAttribute.fromColor(C.Color.fromCssColorString(colors[t.layer]||'#969d9d'))}}),appearance,modelMatrix:C.Matrix4.fromTranslation(new C.Cartesian3(...t.origin)),asynchronous:false,allowPicking:false,show:enabled[groups[t.layer]]!==false});
 primitives.add(p);state.loaded.set(t.path,{p,t});
 viewer.scene.requestRender();
}
async function refresh(focus,range,overview=false){
 const serial=++state.serial;state.pending=1;
 const wanted=desired(focus,range,overview);state.wanted=new Set(wanted.map(t=>t.path));
 try{
  if(!wanted.length)throw Error('No tiles for camera');
  for(const [path,row] of state.loaded)if(!state.wanted.has(path)){primitives.remove(row.p);state.loaded.delete(path);}
  const missing=wanted.filter(t=>!state.loaded.has(t.path));
  for(let i=0;i<missing.length;i+=4){if(serial!==state.serial)return;await Promise.all(missing.slice(i,i+4).map(t=>loadTile(t,serial)));}
  if(serial!==state.serial)return;
  // Reuse only local licensed vegetation models in a bounded detail radius.
  const p=cart(focus),max=overview?0:Math.max(100,Math.min(550,range));
  const nearby=state.vegetationRows.filter(x=>C.Cartesian3.distance(cart(x.position),p)<max).sort((a,b)=>C.Cartesian3.distance(cart(a.position),p)-C.Cartesian3.distance(cart(b.position),p)).slice(0,160);
  const ids=new Set(nearby.map(x=>x.id));
  for(const [id,e] of state.vegetation)if(!ids.has(id)){vegetation.remove(e);state.vegetation.delete(id);}
  for(const row of nearby)if(!state.vegetation.has(row.id)){
    const e=vegetation.add({id:row.id,position:cart(row.position),model:{uri:'/assets/'+row.model,scale:1,minimumPixelSize:0},show:enabled.green});state.vegetation.set(row.id,e);
  }
  for(const row of state.signals)row.entity.show=enabled.signals&&!overview&&C.Cartesian3.distance(row.entity.position.getValue(viewer.clock.currentTime),p)<Math.max(400,range*1.5);
  state.ready=true;$('status').textContent=`${state.loaded.size} tiles · ${overview?'Overview LOD':'Native detail'}`;
  viewer.scene.requestRender();
 }catch(e){if(serial===state.serial){fail(e);throw e;}}finally{if(serial===state.serial)state.pending=0;}
}
async function camera(id){
 const preset=state.manifest.cameras.find(x=>x.id===id);if(!preset)throw Error('Unknown camera '+id);
 state.locked=true;state.mode=preset.overview?'overview':'detail';state.focus=preset.focus;
 try{
  if(preset.eye){
    viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
    viewer.camera.setView({destination:cart(preset.eye),orientation:{heading:C.Math.toRadians(preset.heading),pitch:C.Math.toRadians(preset.pitch),roll:0}});
  }else{
    viewer.camera.lookAt(cart(preset.focus),new C.HeadingPitchRange(C.Math.toRadians(preset.heading),C.Math.toRadians(preset.pitch),preset.range));
    viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
  }
  await refresh(preset.focus,preset.range,preset.overview);
  $('camera').value=id;viewer.scene.requestRender();await delay(150);
 }finally{state.locked=false;}
 return status();
}
let dragTimer;
viewer.camera.moveEnd.addEventListener(()=>{
 if(state.locked||!state.manifest||document.body.classList.contains('qa'))return;
 clearTimeout(dragTimer);dragTimer=setTimeout(()=>{
   const p=viewer.camera.positionCartographic;
   const c=[C.Math.toDegrees(p.longitude),C.Math.toDegrees(p.latitude),0];
   const h=Math.max(80,p.height);
   void refresh(c,Math.max(220,h*1.6),h>2100).catch(fail);
 },100);
});
function setLayer(k,v){enabled[k]=v;for(const {p,t} of state.loaded.values())if(groups[t.layer]===k)p.show=v;
 if(k==='green')for(const e of state.vegetation.values())e.show=v;
 if(k==='signals')for(const r of state.signals)r.entity.show=v&&state.mode==='detail';
 if(k==='vehicles')for(const e of state.vehicles.values())e.show=v;
 viewer.scene.requestRender();
}
let replay=null,frameIndex=0,timer=null;
async function ensureReplay(){if(!replay){replay=await fetchJson('/scene/replay/replay.json');$('time').max=String(replay.frames.length-1);}return replay;}
async function showFrame(i){
 const r=await ensureReplay();i=Math.max(0,Math.min(r.frames.length-1,i));frameIndex=i;
 const frame=r.frames[i],ids=new Set();state.lastPose=[];
 for(const v of frame.vehicles){ids.add(v.id);const pos=cart(v.position);
  const orientation=C.Transforms.headingPitchRollQuaternion(pos,new C.HeadingPitchRoll(C.Math.toRadians(v.heading-90),0,0));
  let e=state.vehicles.get(v.id);
  if(!e){e=viewer.entities.add({id:'vehicle-'+v.id,position:pos,orientation,model:{uri:asset[v.class]||asset.passenger,scale:1,minimumPixelSize:0},show:enabled.vehicles});state.vehicles.set(v.id,e);}
  else{e.position=pos;e.orientation=orientation;e.show=enabled.vehicles;}
  const actual=e.position.getValue(viewer.clock.currentTime);
  state.lastPose.push({id:v.id,error_m:C.Cartesian3.distance(actual,new C.Cartesian3(...v.ecef)),lane:v.lane,z:v.xyz[2]});
 }
 for(const [id,e] of state.vehicles)if(!ids.has(id)){viewer.entities.remove(e);state.vehicles.delete(id);}
 $('time').value=String(i);$('clock').textContent=`SUMO t=${frame.time.toFixed(1)} s · ${ids.size} vehicles`;
 viewer.scene.requestRender();return {time:frame.time,poses:state.lastPose};
}
function stop(){if(timer){clearInterval(timer);timer=null;}$('play').textContent='Phát replay';}
function status(){return {ready:state.ready,error:state.error,errors:[...errors],transportRetries:[...transportRetries],loaded:state.loaded.size,wanted:state.wanted.size,pending:state.pending,frames:state.frames,triangles:[...state.loaded.values()].reduce((a,r)=>a+r.t.triangles,0),layers:[...new Set([...state.loaded.values()].map(r=>r.t.layer))],vehicles:state.vehicles.size,poses:state.lastPose};}
async function frameForTier(tier){
 const r=await ensureReplay(),ex=r.tier_examples[tier];if(!ex)throw Error('missing tier '+tier);
 const i=r.frames.findIndex(f=>f.time===ex.time);await showFrame(i);
 state.locked=true;
 try{viewer.camera.lookAt(cart(ex.vehicle.position),new C.HeadingPitchRange(.75,-.35,90));viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);state.mode='detail';await refresh(ex.vehicle.position,90,false);}finally{state.locked=false;}
 return status();
}
async function settle(){let old=state.frames;for(let i=0;i<4;i++){viewer.scene.requestRender();await delay(90);}if(state.frames<=old)throw Error('No rendered frame');return status();}
function pixels(){
 const canvas=viewer.scene.canvas,small=document.createElement('canvas');small.width=96;small.height=64;
 const ctx=small.getContext('2d',{willReadFrequently:true});ctx.drawImage(canvas,0,0,96,64);const d=ctx.getImageData(0,0,96,64).data;
 const colors=new Set();let road=0;
 for(let i=0;i<d.length;i+=4){colors.add(`${d[i]>>3},${d[i+1]>>3},${d[i+2]>>3}`);if(d[i]<130&&d[i+1]<135&&d[i+2]<140&&Math.max(d[i],d[i+1],d[i+2])-Math.min(d[i],d[i+1],d[i+2])<40)road++;}
 return {colors:colors.size,dark_pixels:road,pixels:96*64,width:canvas.width,height:canvas.height};
}

function moveCamera(action){
 const cam=viewer.camera;
 if(action==='orbit'&&state.focus){
  const target=cart(state.focus),range=Math.max(2,C.Cartesian3.distance(cam.positionWC,target));
  cam.lookAt(target,new C.HeadingPitchRange(cam.heading+.045,Math.min(-.035,cam.pitch),range));
  cam.lookAtTransform(C.Matrix4.IDENTITY);
 }
 if(action==='pan')cam.moveRight(15);
 if(action==='zoom')cam.zoomIn(15);
 if(action==='left')cam.moveLeft(15);
 if(action==='up')cam.moveUp(15);
 if(action==='down')cam.moveDown(15);
 if(action==='out')cam.zoomOut(15);
 viewer.scene.requestRender();
}
window.addEventListener('keydown',e=>{
 if(e.target instanceof HTMLInputElement||e.target instanceof HTMLSelectElement)return;
 const k={q:'orbit',d:'pan',a:'left',w:'zoom',s:'out',r:'up',f:'down'}[e.key.toLowerCase()];
 if(k){e.preventDefault();moveCamera(k);}
});
function exerciseCamera(){
 const cam=viewer.camera,dist=(p,q)=>C.Cartesian3.distance(p,q);
 const run=k=>{const p=C.Cartesian3.clone(cam.positionWC),d=C.Cartesian3.clone(cam.directionWC);moveCamera(k);return dist(p,cam.positionWC)>0.01||dist(d,cam.directionWC)>0.001;};
 return {orbit:run('orbit'),pan:run('pan'),zoom:run('zoom')};
}
window.refluxPreview={status,camera,showFrame,frameForTier,settle,pixels,setLayer,exerciseCamera,cameraPose:()=>({position:[viewer.camera.positionWC.x,viewer.camera.positionWC.y,viewer.camera.positionWC.z],direction:[viewer.camera.directionWC.x,viewer.camera.directionWC.y,viewer.camera.directionWC.z]}),qa:()=>document.body.classList.add('qa')};

async function init(){
 state.manifest=await fetchJson('/scene/scene.json');state.vegetationRows=await fetchJson('/scene/environment/vegetation.json');
 const heads=await fetchJson('/scene/roads/signal_heads.json');
 for(const h of heads){const entity=viewer.entities.add({id:'signal-'+h.id,position:cart(h.position),point:{pixelSize:5,color:C.Color.DARKSLATEGRAY,outlineColor:C.Color.WHITE,outlineWidth:1},show:false});state.signals.push({entity,h});}
 for(const c of state.manifest.cameras){const o=document.createElement('option');o.value=c.id;o.textContent=c.id+' · '+c.label;$('camera').append(o);}
 for(const [k,label] of Object.entries(labels)){const el=document.createElement('label'),cb=document.createElement('input');cb.type='checkbox';cb.checked=true;cb.onchange=()=>setLayer(k,cb.checked);el.append(cb,document.createTextNode(' '+label));$('layers').append(el);}
 $('revision').textContent=state.manifest.revision;
 $('applyCamera').onclick=()=>camera($('camera').value).catch(fail);$('reset').onclick=()=>camera('CAM01').catch(fail);
 $('time').oninput=()=>{stop();void showFrame(Number($('time').value)).catch(fail);};
 $('play').onclick=async()=>{if(timer){stop();return;}try{await ensureReplay();$('play').textContent='Tạm dừng';await showFrame(frameIndex);timer=setInterval(()=>{if(frameIndex>=replay.frames.length-1){stop();return;}void showFrame(frameIndex+1).catch(e=>{stop();fail(e);});},500);}catch(e){fail(e);}};
 await camera('CAM01');await settle();
}
init().catch(fail);
