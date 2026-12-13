import {chromium} from 'playwright-core';
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
const out=process.argv[2],base=process.argv[3]??'http://127.0.0.1:8770';
if(!out)throw Error('Evidence directory required');mkdirSync(out,{recursive:true});
const browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1440,height:900}});page.on('dialog',d=>d.accept());
const issues=[],results={maps:{},native:{},status:'FAIL'};page.on('pageerror',e=>issues.push(String(e)));
const ready=(key)=>page.waitForFunction(k=>{const s=window.__reflux;return s&&!s.busy&&(!k||s.map===k)&&(s.ready||s.error)},key,{timeout:120000});
const environment=()=>page.waitForFunction(()=>{const s=window.__reflux;return s?.environmentState==='ready'||s?.environmentState==='failed'||!!s?.error},{},{timeout:180000});
const check=async(k)=>{let s=await page.evaluate(()=>({ready:window.__reflux.ready,renderReady:window.__reflux.renderReady,error:window.__reflux.error,tiles:window.__reflux.tiles,environmentState:window.__reflux.environmentState,loadedRoads:window.__reflux.loadedRoads}));if(s.error||!s.ready||!s.renderReady||s.environmentState!=='ready'||!s.loadedRoads)throw Error(k+': '+JSON.stringify(s));return s};
const select=async(k,v)=>{await page.getByLabel(k,{exact:true}).selectOption(v);await ready(k==='Bản đồ'?v:undefined);if(k==='Bản đồ')await environment()};
try{
 await page.goto(base,{waitUntil:'domcontentloaded'});await ready('m01');await environment();await check('m01');
 for(const k of ['m01','m02','m03','m04']){
  let t=Date.now();if(k!=='m01')await select('Bản đồ',k);
  await page.getByRole('button',{name:'Toàn cảnh',exact:true}).first().click();await page.waitForTimeout(2500);
  await page.screenshot({path:join(out,k+'-overview.png')});
  await page.getByRole('button',{name:'Góc nhìn 3D',exact:true}).click();await page.waitForTimeout(2500);
  await page.screenshot({path:join(out,k+'-perspective.png')});
  await page.getByRole('button',{name:'Mặt đường',exact:true}).click();await page.waitForTimeout(2000);
  await page.screenshot({path:join(out,k+'-road.png')});
  let s=await check(k);
  results.maps[k]={status:'LOADED',tiles:s.tiles,elapsed_ms:Date.now()-t};
 }
 // Live browser on all five event cases; existing native files, no rebuild.
 for(const [k,event] of [['m01','urban'],['m02','construction'],['m03','diff'],['m03','flood'],['m04','highway']]){
  let s=await page.evaluate(()=>window.__reflux);
  if(s.map!==k)await select('Bản đồ',k);
  await select('Sự kiện',event);
  await page.getByRole('button',{name:'Bắt đầu',exact:true}).click();
  await page.waitForFunction(()=>window.__reflux?.state?.status==='RUNNING',{},{timeout:60000});
  let fps=[],peak=0,active=false,restored=false;
  const deadline=Date.now()+90000;
  while(Date.now()<deadline){
   await page.waitForTimeout(500);s=await page.evaluate(()=>window.__reflux);
   if(s.error||!s.renderReady||s.state.status==='FAILED')throw Error(event+': '+s.error);
   peak=Math.max(peak,s.state.vehicle_count);if(s.fps>0)fps.push(s.fps);
   active ||=s.frame?.event?.phase==='ACTIVE';restored ||=s.frame?.event?.phase==='RESTORED';
   if(restored&&s.frame?.simulation_ms>=17000)break;
  }
  if(!active||!restored||peak<1)throw Error('event not observed '+event);
  await page.screenshot({path:join(out,k+'-'+event+'-live.png')});
  await page.getByRole('button',{name:'Tạm dừng',exact:true}).click();
  await page.waitForFunction(()=>window.__reflux?.state?.status==='PAUSED');
  await page.getByRole('button',{name:'Tiếp tục',exact:true}).click();
  await page.waitForFunction(()=>window.__reflux?.state?.status==='RUNNING');
  await page.getByRole('button',{name:'Kết thúc',exact:true}).click();
  await page.waitForFunction(()=>window.__reflux?.state?.status==='STOPPED');
  results.native[event]={status:'PASS',peak,active,restored,fps};
 }
 if(issues.length)throw Error(issues.join('; '));results.performance={map_load_elapsed_includes_screenshot_wait:true,headless_fps_is_not_windows_interactive_benchmark:true};results.status='BROWSER_NATIVE_PASS_VISUAL_REVIEW_REQUIRED';
}catch(e){results.error=String(e);try{await page.screenshot({path:join(out,'FAIL.png')})}catch{}process.exitCode=1}
finally{results.page_errors=issues;writeFileSync(join(out,'BROWSER.json'),JSON.stringify(results,null,2));await browser.close()}
