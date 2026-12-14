import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
const [url,out,frontend]=process.argv.slice(2);
const {chromium}=createRequire(path.join(frontend,'package.json'))('playwright-core');
const admin=process.env.REFLUX_QA_ADMIN,observer=process.env.REFLUX_QA_OBSERVER;
if(!admin||!observer)throw Error('Missing ephemeral QA credentials');
fs.mkdirSync(out,{recursive:true});
const report={status:'FAIL',actions:[],samples:[],snapshots:[],errors:[]};
const candidates=[process.env.REFLUX_BROWSER,path.join(process.env['ProgramFiles(x86)']||'','Microsoft/Edge/Application/msedge.exe'),path.join(process.env.ProgramFiles||'','Google/Chrome/Application/chrome.exe')].filter(Boolean);
const executablePath=candidates.find(p=>fs.existsSync(p));
let browser,page;
const need=(ok,msg)=>{if(!ok)throw Error(msg);};
const key=x=>JSON.stringify(x);
try{
 browser=await chromium.launch({executablePath,headless:true,args:['--enable-webgl','--ignore-gpu-blocklist','--disable-background-networking']});
 page=await browser.newPage({viewport:{width:1440,height:900}});const frames=new Map();
 report.consoleErrors=[];report.failedRequests=[];
 page.on('console',m=>{if(m.type()==='error')report.consoleErrors.push(m.text());});
 page.on('requestfailed',r=>report.failedRequests.push({url:new URL(r.url()).pathname,error:r.failure()?.errorText}));
 page.on('dialog',d=>d.accept(admin));
 page.on('pageerror',e=>report.errors.push(String(e)));
 page.on('response',async r=>{if(new URL(r.url()).pathname==='/api/v1/native-frame'&&r.status()===200){const f=await r.json();frames.set(key(f.identity),f);report.snapshots.push(f);}});
 await page.goto(url+'?live=1&qa=1&camera=CAM03');
 await page.locator('[data-session-action="start"]').waitFor({state:'attached',timeout:120000});
 await page.evaluate(()=>document.body.classList.remove('qa'));
 const get=async(token=admin)=>{const r=await page.request.get(new URL('/api/v1/session',url).href,{headers:{'x-reflux-token':token}});need(r.ok(),'session read');return r.json();};
 const action=async(name)=>{
  const before=(await get()).session;
  await page.locator('[data-session-action="'+name+'"]').click();
  const expected={start:'RUNNING',pause:'PAUSED',step:'PAUSED',resume:'RUNNING',reset:'RUNNING',stop:'STOPPED'}[name];
  for(let i=0;i<100;i++){
   const after=(await get()).session;
   if(after.status===expected&&(name!=='step'||after.tick===before.tick+1)&&(name!=='reset'||after.run_id!==before.run_id)){
    report.actions.push({action:name,before,after});return after;
   }
   await page.waitForTimeout(50);
  }
  throw Error('UI action did not complete: '+name);
 };
 const sample=async()=>{
  const rendered=await page.evaluate(()=>window.refluxPreview.liveFrame());
  if(!rendered)return;
  const f=frames.get(key(rendered.identity));need(f,'rendered identity absent from actual backend responses');
  const expected=new Map(f.vehicles.map(v=>[v.id,v]));need(expected.size===rendered.poses.length,'entity count mismatch');
  let error=0;
  for(const p of rendered.poses){const v=expected.get(p.id);need(v,'unknown rendered vehicle');error=Math.max(error,Math.hypot(...p.ecef.map((x,i)=>x-v.ecef[i])));}
  need(error<=.02,'rendered position mismatch');
  const signals=new Map(f.signals.map(s=>[s.signal_id,s.state]));
  for(const s of rendered.signals){const ch=signals.get(s.tls)?.[Number(s.link_index)];const color=ch==='G'||ch==='g'?'rgb(0,255,0)':ch==='r'?'rgb(255,0,0)':ch==='y'||ch==='Y'?'rgb(255,255,0)':'rgb(47,79,79)';need(s.color===color,'rendered signal state mismatch');}
  need(key(rendered.event_sequence)===key(f.event_sequence),'event sequence mismatch');
  need(f.event_sequence.every((s,i,a)=>!i||s>a[i-1]),'unordered events');
  const backend=(await get()).session,lag=backend.run_id===rendered.identity.run_id?backend.tick-rendered.identity.tick:null;
  need(lag===null||(lag>=0&&lag<=2),'browser frame lag exceeds two ticks');
  need(rendered.renderedAt-rendered.receivedAt<=1000,'receive to render latency exceeds 1000ms');
  report.samples.push({identity:rendered.identity,vehicle_count:rendered.poses.length,max_ecef_error_m:error,lag_ticks:lag,receive_to_render_ms:rendered.renderedAt-rendered.receivedAt,signals_checked:rendered.signals.length});
 };
 await action('start');
 for(let i=0;i<48;i++){await page.waitForTimeout(250);await sample();}
 await action('pause');await page.waitForTimeout(600);const paused=(await get()).session.tick;
 await page.waitForTimeout(700);need((await get()).session.tick===paused,'paused clock advanced');await sample();
 await action('step');await page.waitForTimeout(600);await sample();
 await action('resume');await page.waitForTimeout(750);await sample();
 await page.screenshot({path:path.join(out,'live.png')});
 const observation=await get(observer);need(!('traffic' in observation),'truth exposed to observer');
 for(const [method,endpoint] of [['get','/api/v1/native-frame'],['post','/api/v1/session/pause']]){
  const r=await page.request[method](new URL(endpoint,url).href,{headers:{'x-reflux-token':observer}});need(r.status()===403,'observer boundary failed');
 }
 report.observer_boundaries={truth_absent:true,native_frame_forbidden:true,mutation_forbidden:true};
 const reset=await action('reset');await page.waitForTimeout(700);await sample();
 need(report.snapshots.some(f=>f.identity.run_id===reset.run_id),'reset frame not observed');
 await action('stop');await page.waitForTimeout(700);await sample();
 const status=await page.evaluate(()=>window.refluxPreview.status());need(!status.error&&!status.errors.length,'renderer errors');
 need(report.samples.filter(s=>s.vehicle_count>0).length>=10,'insufficient nonempty live frames');
 report.gpu=await page.evaluate(()=>window.refluxPreview.gpuInfo());
 report.status='PASS';
}catch(e){report.errors.push(String(e.stack||e));if(page){report.renderer=await page.evaluate(()=>window.refluxPreview?.status()).catch(()=>null);await page.screenshot({path:path.join(out,'failure.png')}).catch(()=>{});}process.exitCode=1;}
finally{if(browser)await browser.close();fs.writeFileSync(path.join(out,'live_browser.json'),JSON.stringify(report,null,2));}
