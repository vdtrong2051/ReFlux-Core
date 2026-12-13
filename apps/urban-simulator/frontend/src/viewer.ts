// Cesium's official prebuilt browser distribution, copied locally at build.
const C=(window as any).Cesium;
export type Tile={path:string;origin:number[];radius:number;triangles:number;layer:string;sha256:string};
export type Manifest={key:string;label:string;bounds:number[];tiles:Tile[];network_sha256:string;landmarks?:{kind:string;name:string;position:number[];deepest?:number[];edge:string}[];visual_structure_revision?:string};
const vehicleAssets:Record<string,string>={car:'/assets/car-kit/Models/GLB format/sedan.glb',passenger:'/assets/car-kit/Models/GLB format/sedan.glb',motorcycle:'/assets/visual_v2/scooter.glb',bus:'/assets/visual_v2/bus.glb',truck:'/assets/visual_v2/truck.glb'};
const palette:Record<string,string>={roads:'#505963',markings:'#e6e5d8',structures:'#90979b',buildings:'#d6d2c6',water:'#83b5c7',green:'#9db68b',terrain:'#b7c7a2',terrain_detail:'#b7c7a2',bridge_decks:'#a4a8a7',barriers:'#c4c5bf',bridge_piers:'#a6aaa8',tunnel_walls:'#9da4a6',tunnel_roofs:'#b9b9b2'};
export class UrbanView{
 viewer:any; roadPrimitives:any; environmentAbort:AbortController|null=null; environmentState="idle"; manifest:Manifest|null=null; generation=0; mapReady=false; loaded=new Map<string,any>(); loading=new Set<string>(); failed=new Set<string>(); layers:Record<string,boolean>={roads:true,markings:true,structures:true,buildings:true,water:true,green:true,terrain:true,overview:true,vegetation:true,vehicles:true,signals:true,infrastructure:true};
 vehicles=new Map<string,any>(); motion=new Map<string,{start:any;end:any;at:number;orientation:any}>(); animation=0; signals=new Map<string,any>(); eventMarkers:any[]=[]; environment:any[]=[]; sceneModels:any[]=[]; selected:any=null; followed:string|null=null; timer:any; frames=0;fps=0;last=performance.now();quality='Balanced'; onSelect:(v:any)=>void; onMetric:(fps:number,tiles:number)=>void; onError:(s:string)=>void;
 constructor(el:HTMLElement,onSelect:(v:any)=>void,onMetric:(fps:number,tiles:number)=>void,onError:(s:string)=>void){
  this.onSelect=onSelect;this.onMetric=onMetric;this.onError=onError;
  this.viewer=new C.Viewer(el,{animation:false,timeline:false,baseLayer:false,baseLayerPicker:false,geocoder:false,homeButton:false,sceneModePicker:false,navigationHelpButton:false,fullscreenButton:false,infoBox:false,selectionIndicator:false,terrainProvider:new C.EllipsoidTerrainProvider(),requestRenderMode:true,maximumRenderTimeChange:Infinity});
  this.roadPrimitives=this.viewer.scene.primitives.add(new C.PrimitiveCollection());
  this.viewer.scene.globe.show=false;if(this.viewer.scene.skyBox)this.viewer.scene.skyBox.show=false;this.viewer.scene.backgroundColor=C.Color.fromCssColorString('#b9cbd7');if(this.viewer.scene.skyAtmosphere)this.viewer.scene.skyAtmosphere.show=false;if(this.viewer.scene.sun)this.viewer.scene.sun.show=false;if(this.viewer.scene.moon)this.viewer.scene.moon.show=false;
  this.viewer.scene.screenSpaceCameraController.minimumZoomDistance=2;
  this.viewer.scene.screenSpaceCameraController.inertiaSpin=.7;this.viewer.scene.screenSpaceCameraController.inertiaTranslate=.65;
  this.viewer.scene.postRender.addEventListener(()=>this.frames++);
  this.viewer.scene.renderError.addEventListener((_scene:any,e:any)=>{this.mapReady=false;this.onError("Cesium render: "+String(e))});
  this.viewer.camera.changed.addEventListener(()=>this.refreshTiles());
  this.viewer.camera.percentageChanged=.05;
  this.viewer.screenSpaceEventHandler.setInputAction((m:any)=>{const p=this.viewer.scene.pick(m.position);const ent=p?.id;this.selected=ent?.properties?.reflux?.getValue?.()??null;onSelect(this.selected)},C.ScreenSpaceEventType.LEFT_CLICK);
  const animate=()=>{if(this.viewer.isDestroyed())return;const now=performance.now();for(const [id,m] of this.motion){const e=this.vehicles.get(id);if(!e){this.motion.delete(id);continue}const t=Math.min(1,(now-m.at)/100);e.position=C.Cartesian3.lerp(m.start,m.end,Math.max(0,t),new C.Cartesian3());if(t>=1)this.motion.delete(id)}this.animation=requestAnimationFrame(animate)};this.animation=requestAnimationFrame(animate);this.timer=setInterval(()=>{this.refreshTiles();let now=performance.now();if(now-this.last>=1000){this.fps=Math.round(this.frames*1000/(now-this.last));this.frames=0;this.last=now;this.onMetric(this.fps,this.loaded.size)}},250);
 }
 clear(){this.generation++;this.environmentAbort?.abort();this.environmentAbort=null;this.environmentState="idle";this.mapReady=false;this.manifest=null;this.loaded.clear();this.loading.clear();this.failed.clear();this.vehicles.clear();this.motion.clear();this.signals.clear();this.environment=[];this.sceneModels=[];this.eventMarkers=[];this.followed=null;this.viewer.trackedEntity=undefined;this.viewer.entities.removeAll();this.roadPrimitives.removeAll();this.viewer.dataSources.removeAll();this.viewer.scene.requestRender()}
 async open(m:Manifest){
  this.clear();this.manifest=m;this.viewer.entities.add({id:'ground',rectangle:{coordinates:C.Rectangle.fromDegrees(...m.bounds),height:-0.55,material:C.Color.fromCssColorString(palette.terrain),outline:false},show:this.layers.terrain});this.camera('overview');const gen=this.generation;await this.refreshTiles(true);for(let i=0;i<150&&gen===this.generation&&this.loaded.size===0&&this.loading.size>0;i++)await new Promise(r=>setTimeout(r,50));if(gen!==this.generation)return;this.mapReady=this.loaded.size>0;this.viewer.scene.requestRender();if(!this.mapReady)throw Error('Không tải được mặt đường');
  void this.loadEnvironment(gen);
 }
 async refreshTiles(wait=false){
  const m=this.manifest;if(!m||this.viewer.isDestroyed())return;const gen=this.generation;let cam=this.viewer.camera.positionWC;
  const distance=(t:Tile)=>C.Cartesian3.distance(cam,new C.Cartesian3(...t.origin))-t.radius;
  const height=Math.max(100,this.viewer.camera.positionCartographic.height);const overview=height>2200;
  const ground=this.viewer.entities.getById('ground');if(ground)ground.show=this.layers.terrain&&overview;
  const sorted=m.tiles.filter(t=>overview?t.layer==='overview':t.layer!=='overview'&&t.layer!=='terrain').sort((a,b)=>distance(a)-distance(b));
  const limit=this.quality==='Performance'?48:this.quality==='Presentation'?110:80;
  let targets=sorted.filter(t=>distance(t)<Math.max(950,height*2.2));if(!targets.length)targets=sorted.slice(0,8);
  const road=targets.filter(t=>t.layer==='roads'||t.layer==='overview');const detail=targets.filter(t=>t.layer!=='roads'&&t.layer!=='overview');targets=[...road.slice(0,limit),...detail.slice(0,limit*2)];
  const wanted=new Set(targets.map(t=>t.path));for(const [id,p] of this.loaded)if(!wanted.has(id)){this.roadPrimitives.remove(p);this.loaded.delete(id)}
  const tasks=targets.filter(t=>!this.loaded.has(t.path)&&!this.loading.has(t.path)&&!this.failed.has(t.path)).slice(0,wait?12:Math.max(0,8-this.loading.size));
  await Promise.all(tasks.map(async t=>{this.loading.add(t.path);try{
   const r=await fetch('/api/v1/maps/'+m.key+'/assets/'+t.path);if(!r.ok)throw Error(t.path);const b=await r.arrayBuffer();if(gen!==this.generation||this.viewer.isDestroyed())return;
   const h=new DataView(b);const n=h.getUint32(0,true),i=h.getUint32(4,true);if(b.byteLength!==8+12*n+4*i||i%3)throw Error('invalid binary '+t.path);
   const pos=new Float64Array(new Float32Array(b,8,n*3));const ind=new Uint32Array(b,8+12*n,i);
   const geom=new C.Geometry({attributes:{position:new C.GeometryAttribute({componentDatatype:C.ComponentDatatype.DOUBLE,componentsPerAttribute:3,values:pos})},indices:ind,primitiveType:C.PrimitiveType.TRIANGLES,boundingSphere:new C.BoundingSphere(C.Cartesian3.ZERO,t.radius)});
   const group=['bridge_decks','bridge_piers','barriers','tunnel_walls'].includes(t.layer)?'structures':['terrain_detail','tunnel_roofs'].includes(t.layer)?'terrain':t.layer;
   const textures:Record<string,string>={roads:'asphalt_color.jpg',bridge_decks:'concrete_color.jpg',bridge_piers:'concrete_color.jpg',barriers:'concrete_color.jpg',tunnel_walls:'concrete_color.jpg',tunnel_roofs:'concrete_color.jpg',terrain_detail:'grass_color.jpg'};
   let appearance:any;let attributes:any={color:C.ColorGeometryInstanceAttribute.fromColor(C.Color.fromCssColorString(palette[t.layer]??palette.roads))};
   if(textures[t.layer]&&this.quality!=='Performance'){
    const centre=new C.Cartesian3(...t.origin),basis=C.Transforms.eastNorthUpToFixedFrame(centre),rotation=C.Matrix4.getMatrix3(basis,new C.Matrix3());
    const east=C.Matrix3.getColumn(rotation,0,new C.Cartesian3()),north=C.Matrix3.getColumn(rotation,1,new C.Cartesian3());
    const uv=new Float32Array(n*2);const scale=t.layer==='terrain_detail'?12:4;
    for(let j=0;j<n;j++){const x=pos[j*3],y=pos[j*3+1],z=pos[j*3+2];uv[j*2]=(x*east.x+y*east.y+z*east.z)/scale;uv[j*2+1]=(x*north.x+y*north.y+z*north.z)/scale}
    geom.attributes.st=new C.GeometryAttribute({componentDatatype:C.ComponentDatatype.FLOAT,componentsPerAttribute:2,values:uv});
    C.GeometryPipeline.computeNormal(geom);
    appearance=new C.MaterialAppearance({materialSupport:C.MaterialAppearance.MaterialSupport.TEXTURED,material:C.Material.fromType('Image',{image:'/assets/visual_v2/'+textures[t.layer],repeat:new C.Cartesian2(1,1)}),translucent:false,closed:false,faceForward:true});
    attributes={};
   }else appearance=new C.PerInstanceColorAppearance({flat:true,translucent:false,closed:false});
   const prim=new C.Primitive({geometryInstances:new C.GeometryInstance({geometry:geom,attributes}),appearance,modelMatrix:C.Matrix4.fromTranslation(new C.Cartesian3(...t.origin)),asynchronous:false,allowPicking:false,show:this.layers[group]!==false});
   if(gen!==this.generation||this.viewer.isDestroyed()){prim.destroy();return}this.roadPrimitives.add(prim);this.loaded.set(t.path,prim);this.viewer.scene.requestRender()
  }catch(e){if(gen===this.generation){this.failed.add(t.path);this.onError(String(e))}}finally{if(gen===this.generation)this.loading.delete(t.path)}}));
 }
 async loadEnvironment(gen:number){
  if(!this.manifest)return;const m=this.manifest;
  const abort=new AbortController();this.environmentAbort=abort;this.environmentState="loading";
  const current=()=>gen===this.generation&&!this.viewer.isDestroyed()&&!abort.signal.aborted;
  try{const r=await fetch('/api/v1/maps/'+m.key+'/assets/environment.geojson',{signal:abort.signal});if(r.status===404)throw Error('Thiếu dữ liệu cảnh quan');if(!r.ok)throw Error('environment');const data=await r.json();if(!current())return;
   const ar=await fetch('/api/v1/maps/'+m.key+'/assets/scene_assets.json',{signal:abort.signal});
   if(!ar.ok)throw Error('Thiếu gói model cảnh quan');
   const scene=await ar.json();if(!current())return;
   const modelFeatures=new Set<string>(scene.models.filter((x:any)=>x.feature_id!=null).map((x:any)=>String(x.feature_id)));

   // Batch static footprint polygons by layer; building extrusion honors modeled heights.
   for(const layer of ['buildings','water','green','vegetation']){
    const features=data.features.filter((f:any)=>f.properties.layer===layer&&layer!=='vegetation');
    if(!features.length)continue;const ds=await C.GeoJsonDataSource.load({type:'FeatureCollection',features},{clampToGround:false,stroke:C.Color.TRANSPARENT,fill:C.Color.fromCssColorString(palette[layer]??'#7b966c'),markerSize:12});
    if(!current())return;
    ds.name=layer;for(const ent of ds.entities.values){if(ent.polygon){ent.polygon.height=layer==='water'?-0.15:-0.1;if(layer==='buildings')ent.polygon.extrudedHeight=ent.properties.height.getValue();if(layer==='buildings'){
       const id=String(ent.properties.id?.getValue()??ent.id);
       const h=Number(ent.properties.height.getValue());
       const tint=['#d4cec2','#c4c8c6','#e3d8c8','#c3c9c4','#d9c3b4'][Math.abs([...id].reduce((a,c)=>a+c.charCodeAt(0),0))%5];
       ent.polygon.material=C.Color.fromCssColorString(h>22?'#b9c3c9':tint);
       if(modelFeatures.has(id))ent.polygon.distanceDisplayCondition=new C.DistanceDisplayCondition(750,1e9);
      }else ent.polygon.material=C.Color.fromCssColorString(palette[layer]);
      ent.polygon.outline=false}if(layer==='vegetation'&&ent.position){ent.billboard=undefined;ent.model={uri:'/assets/visual_v2/tree.glb',scale:1,minimumPixelSize:2,maximumScale:2}}}
    ds.show=this.layers[layer]!==false;await this.viewer.dataSources.add(ds);
    if(!current()){if(!this.viewer.isDestroyed())this.viewer.dataSources.remove(ds,true);return}
    this.environment.push(ds);this.viewer.scene.requestRender()
   }
   if(current()){
    for(const row of scene.models){
     const position=C.Cartesian3.fromDegrees(...row.position);
     const orientation=C.Transforms.headingPitchRollQuaternion(position,new C.HeadingPitchRoll(C.Math.toRadians(row.heading),0,0));
     const entity=this.viewer.entities.add({id:'scene-'+row.id,position,orientation,model:{uri:row.model,scale:row.scale,distanceDisplayCondition:new C.DistanceDisplayCondition(0,row.max_distance)},show:this.layers[row.layer]!==false});
     this.sceneModels.push({entity,layer:row.layer});
    }
    this.environmentState="ready";this.viewer.scene.requestRender();
   }
  }catch(e){if(current()){this.environmentState="failed";this.onError('Môi trường: '+String(e))}}finally{if(this.environmentAbort===abort)this.environmentAbort=null}
 }
 camera(mode:string){const b=this.manifest?.bounds;if(!b)return;const lon=(b[0]+b[2])/2,lat=(b[1]+b[3])/2;
  this.viewer.trackedEntity=undefined;this.followed=null;
  if(mode==='overview'||mode==='2d')this.viewer.camera.setView({destination:C.Rectangle.fromDegrees(...b),orientation:{heading:0,pitch:-Math.PI/2,roll:0}});
  else{const focus:Record<string,number[]>={m01:[108.178850589,16.062050068],m02:[108.22,16.017],m03:[108.224,16.063],m04:[108.125,16.006]};const p=focus[this.manifest!.key]??[lon,lat];const bridge=this.manifest?.landmarks?.filter(l=>l.kind==='bridge').find(l=>this.manifest?.key==='m01'?l.name.includes('Ngã ba Huế'):this.manifest?.key==='m02'?l.name.includes('Hòa Xuân'):this.manifest?.key==='m03'?l.name.includes('Rồng'):l.name.includes('Túy Loan'));
   const focusPoint=(mode==='road'&&bridge)?bridge.position:(this.manifest?.key!=='m01'&&bridge)?bridge.position:[p[0],p[1],5];
   this.focusAt(focusPoint,mode==='road'?55:mode==='side'?240:mode==='detail'?270:mode==='top-detail'?370:450,mode==='road'?-.06:mode==='side'?-.08:mode==='top-detail'?-1.52:-.53,mode==='side'?1.1:.75)}
  this.viewer.scene.requestRender();void this.refreshTiles()
 }
 focusAt(p:number[],range:number,pitch:number,heading:number){this.viewer.trackedEntity=undefined;this.followed=null;
  this.viewer.camera.lookAt(C.Cartesian3.fromDegrees(p[0],p[1],p[2]??0),new C.HeadingPitchRange(heading,pitch,range));
  this.viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);this.viewer.scene.requestRender();void this.refreshTiles()}
 landmark(kind:string,index=0,cutaway=false){const l=this.manifest?.landmarks?.filter(x=>x.kind===kind)[index];if(!l)return false;
  if(cutaway)this.setLayer('terrain',false);const p=cutaway&&l.deepest?l.deepest:l.position;
  this.focusAt(p,kind==='tunnel'?75:180,kind==='tunnel'?-.33:-.4,.9);return true}
 detailReady(){const h=this.viewer.camera.positionCartographic.height;const near=h<2200;const m=this.manifest;if(!m)return false;
  const cam=this.viewer.camera.positionWC;const distance=(t:Tile)=>C.Cartesian3.distance(cam,new C.Cartesian3(...t.origin))-t.radius;
  const needed=m.tiles.filter(t=>near?(['roads','bridge_decks','bridge_piers','barriers','tunnel_walls','terrain_detail','tunnel_roofs'].includes(t.layer)&&distance(t)<Math.max(150,h*.8)):t.layer==='overview');
  return needed.length>0&&needed.every(t=>this.loaded.has(t.path))&&this.loading.size===0}
 setLayer(layer:string,on:boolean){this.layers[layer]=on;if(layer==='roads')this.layers.overview=on;if(layer==='terrain'){const ground=this.viewer.entities.getById('ground');if(ground)ground.show=on&&this.viewer.camera.positionCartographic.height>2200;}for(const t of this.manifest?.tiles??[]){if((t.layer===layer||(layer==='roads'&&t.layer==='overview')||(layer==='structures'&&['bridge_decks','bridge_piers','barriers','tunnel_walls'].includes(t.layer))||(layer==='terrain'&&['terrain_detail','tunnel_roofs'].includes(t.layer)))&&this.loaded.has(t.path))this.loaded.get(t.path).show=on}for(const d of this.environment)if(d.name===layer)d.show=on;for(const a of this.sceneModels)if(a.layer===layer)a.entity.show=on;if(layer==='vehicles')for(const e of this.vehicles.values())e.show=on;if(layer==='signals')for(const e of this.signals.values())e.show=on;this.viewer.scene.requestRender()}
 setQuality(q:string){this.quality=q;this.viewer.resolutionScale=q==='Performance'?.8:1;void this.refreshTiles()}
 setHeads(heads:any[]){for(const e of this.signals.values())this.viewer.entities.remove(e);this.signals.clear();for(const h of heads){const e=this.viewer.entities.add({id:'tls-'+h.id,position:C.Cartesian3.fromDegrees(...h.position),point:{pixelSize:7,color:C.Color.GRAY,outlineColor:C.Color.BLACK,outlineWidth:1,scaleByDistance:new C.NearFarScalar(50,1.4,4000,.25),distanceDisplayCondition:new C.DistanceDisplayCondition(80,100000)},ellipsoid:{radii:new C.Cartesian3(.20,.20,.20),material:C.Color.GRAY,distanceDisplayCondition:new C.DistanceDisplayCondition(0,80)},properties:{reflux:h},show:this.layers.signals});this.signals.set(h.id,e)}this.viewer.scene.requestRender()}
 frame(f:any,status='NEW'){this.viewer.scene.requestRenderMode=status!=='RUNNING';for(const e of this.eventMarkers)this.viewer.entities.remove(e);this.eventMarkers=[];if(!f||f.map!==this.manifest?.key){for(const e of this.vehicles.values())this.viewer.entities.remove(e);this.vehicles.clear();this.motion.clear();this.viewer.scene.requestRender();return}
  const seen=new Set<string>();for(const v of f.vehicles){seen.add(v.id);const pos=C.Cartesian3.fromDegrees(...v.position);const orientation=C.Transforms.headingPitchRollQuaternion(pos,new C.HeadingPitchRoll(C.Math.toRadians(v.heading-90),0,0));let e=this.vehicles.get(v.id);
   if(!e){const kind=Object.keys(vehicleAssets).find(k=>v.type.toLowerCase().includes(k))??'car';e=this.viewer.entities.add({id:'vehicle-'+v.id,position:pos,orientation,model:{uri:vehicleAssets[kind],minimumPixelSize:3,maximumScale:2},show:this.layers.vehicles,properties:{reflux:v}});this.vehicles.set(v.id,e)}else{const start=e.position.getValue(this.viewer.clock.currentTime);if(status==='RUNNING'&&start&&C.Cartesian3.distance(start,pos)<50)this.motion.set(v.id,{start,end:pos,at:performance.now(),orientation});else{e.position=pos;this.motion.delete(v.id)}e.orientation=orientation;e.properties.reflux=v}
  }for(const [id,e] of this.vehicles)if(!seen.has(id)){this.viewer.entities.remove(e);this.vehicles.delete(id);this.motion.delete(id)}
  for(const e of this.signals.values()){const h=e.properties.reflux.getValue();const c=f.signals[h.tls]?.[h.index];const col=c==='G'||c==='g'?C.Color.LIME:c==='r'?C.Color.RED:c==='y'||c==='Y'?C.Color.YELLOW:C.Color.GRAY;e.point.color=col;e.ellipsoid.material=col}
  if(f.event?.phase==='ACTIVE')for(const p of f.event_positions??[]){this.eventMarkers.push(this.viewer.entities.add({position:C.Cartesian3.fromDegrees(...p.position),point:{pixelSize:16,color:C.Color.ORANGE,outlineColor:C.Color.WHITE,outlineWidth:2},label:{text:p.kind==='class_close'?'Hạn chế làn':'Giảm tốc độ',font:'14px Segoe UI',fillColor:C.Color.WHITE,showBackground:true,pixelOffset:new C.Cartesian2(0,-24)}}))}if(this.followed){const e=this.vehicles.get(this.followed);if(e)this.viewer.trackedEntity=e;else this.followed=null}
  this.viewer.scene.requestRender()
 }
 follow(id:string){const e=this.vehicles.get(id);if(e){this.followed=id;this.viewer.trackedEntity=e}}
 zoom(f:number){this.viewer.camera.zoomIn(Math.max(5,this.viewer.camera.positionCartographic.height)*f);this.viewer.scene.requestRender()}
 destroy(){this.environmentAbort?.abort();cancelAnimationFrame(this.animation);clearInterval(this.timer);this.generation++;if(!this.viewer.isDestroyed())this.viewer.destroy()}
}
