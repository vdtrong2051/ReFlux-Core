import {chromium} from 'playwright-core';
import {mkdirSync,writeFileSync,rmSync} from 'node:fs';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
const [out,base,mode='normal',hold]=process.argv.slice(2);
const profile=join(out,'EdgeProfile');
const result={status:'RUNNING',mode,isolated_profile:true,extensions_disabled:true,maps:{},page_errors:[],asset_errors:[],asset_requests:{models:[],textures:[]}};
const args=['--disable-extensions','--disable-component-extensions-with-background-pages','--no-first-run','--no-default-browser-check','--disable-sync','--disable-background-networking','--disable-features=msEdgeSidebarV2'];
let context,page,closing=false,stopRequested=false,readline;
let doneResolve;const done=new Promise(r=>doneResolve=r);
async function close(){
 if(closing)return;closing=true;
 try{if(context)await context.close()}catch(e){result.shutdown_error=String(e)}
 doneResolve();
}
function report(){writeFileSync(join(out,mode==='normal'?'DESKTOP.json':'VISUAL_REVIEW.json'),JSON.stringify(result,null,2))}
const review=mode!=='normal';
const keys=mode==='all'?['m01','m02','m03','m04']:[mode];
try{
 mkdirSync(out,{recursive:true});mkdirSync(profile,{recursive:true});
 readline=createInterface({input:process.stdin,terminal:false});
 readline.on('line',()=>{stopRequested=true;void close()});readline.on('close',()=>{if(!closing){stopRequested=true;void close()}});
 context=await chromium.launchPersistentContext(profile,{channel:'msedge',headless:false,viewport:null,args:[...args,'--start-maximized']});
 if(stopRequested){await context.close();throw Error('STOP_REQUESTED')}
 context.on('close',()=>doneResolve());
 page=context.pages()[0]??await context.newPage();
 page.on('close',()=>void close());
 page.on('pageerror',e=>result.page_errors.push(String(e)));
 page.on('response',r=>{
  if(!r.url().startsWith(base))return;
  if(r.status()>=400)result.asset_errors.push({url:r.url(),status:r.status()});
  else if(r.url().includes('/assets/')&&r.url().endsWith('.glb')&&!result.asset_requests.models.includes(r.url()))result.asset_requests.models.push(r.url());
  else if(r.url().includes('/assets/')&&r.url().endsWith('_color.jpg')&&!result.asset_requests.textures.includes(r.url()))result.asset_requests.textures.push(r.url());
 });
 await page.goto(base+(review?'/?review=1':''),{waitUntil:'domcontentloaded',timeout:60000});
 if(!review){result.status='OPENED';report();await done;result.status=stopRequested?'STOPPED_BY_USER':'CLOSED';}
 else {
  const ready=async(k,detail=false)=>{
   await page.waitForFunction(({k,detail})=>{
    const s=window.__reflux;
    return s&&(s.error||(!s.busy&&s.map===k&&s.ready&&s.renderReady&&s.environmentState==='ready'&&s.loadedRoads>0&&(!detail||s.detailReady)));
   },{k,detail},{timeout:90000});
   const s=await page.evaluate(()=>({map:window.__reflux.map,error:window.__reflux.error,mode:window.__reflux.state?.mode,status:window.__reflux.state?.status,tiles:window.__reflux.tiles,models:window.__reflux.sceneModels,roads:window.__reflux.loadedRoads}));
   if(s.error||s.map!==k||s.mode!=='MAP_REVIEW'||s.status!=='NEW'||s.models<1||s.roads<1)throw Error(JSON.stringify(s));
   return s;
  };
  await ready('m01');
  for(const k of keys){
   console.log('[VISUAL REVIEW]',k);
   if((await page.evaluate(()=>window.__reflux.map))!==k)await page.getByLabel('Bản đồ',{exact:true}).selectOption(k);
   await ready(k);
   let shots=[];
   const capture=async(name,detail=true)=>{
    const s=await ready(k,detail);await page.waitForTimeout(1200);
    await page.screenshot({path:join(out,`${k}-${name}.png`)});shots.push(name);return s;
   };
   for(const mode of ['overview','top-detail','detail','side','road']){
    await page.evaluate(m=>window.__reflux.camera(m),mode);await capture(mode,mode!=='overview');
   }
   // Explicit native bridge/tunnel targets rather than generic map centre.
   const landmarks=await page.evaluate(()=>window.__reflux.landmarks);
   const bridges=landmarks.filter(x=>x.kind==='bridge');
   const tunnel=landmarks.filter(x=>x.kind==='tunnel');
   if(bridges.length){
    let idx=bridges.findIndex(x=>k==='m02'?x.name.includes('Hòa Xuân'):k==='m03'?x.name.includes('Rồng'):k==='m04'?x.name.includes('Túy Loan'):x.name.includes('Ngã ba Huế'));
    if(idx<0)idx=0;
    await page.evaluate(i=>window.__reflux.landmark('bridge',i,false),idx);await capture('bridge');
   }
   if(tunnel.length){
    await page.evaluate(()=>window.__reflux.landmark('tunnel',0,false));await capture('tunnel-portal');
    await page.evaluate(()=>window.__reflux.landmark('tunnel',0,true));await capture('tunnel-cutaway');
    await page.evaluate(()=>window.__reflux.layer('terrain',true));
   }
   const s=await ready(k);result.maps[k]={status:'CAPTURED_REVIEW_REQUIRED',shots,models:s.models,tiles:s.tiles};report();
  }
  if(result.page_errors.length||result.asset_errors.length)throw Error('Browser or asset errors — see report');
  if(!result.asset_requests.models.length||!result.asset_requests.textures.length)throw Error('No actual model/texture response during visual review');
  result.status='CAPTURE_COMPLETE_VISUAL_REVIEW_REQUIRED';report();
  if(hold==='keep-open'){console.log('[REVIEW] Close Edge to finish');await done}
 }
}catch(e){
 if(stopRequested||closing)result.status='STOPPED_BY_USER';
 else{result.status='FAIL';result.error=String(e);console.error(e);if(page)try{await page.screenshot({path:join(out,'FAIL.png')})}catch{}}
}finally{
 await close();readline?.close();
 if(result.shutdown_error)result.status='FAIL';
 report();console.log('[%s] %s',result.status,out);
 try{rmSync(profile,{recursive:true,force:true,maxRetries:3,retryDelay:150})}catch(e){console.log('Profile retained:',String(e))}
 if(result.status==='FAIL')process.exitCode=1;
}
