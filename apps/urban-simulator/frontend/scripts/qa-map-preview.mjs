import {createRequire} from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
const [url,out,frontend,tierArg]=process.argv.slice(2);
if(!url||!out||!frontend)throw Error('usage: qa-map-preview.mjs URL OUTPUT FRONTEND [TIERS]');
const requiredTiers=tierArg?JSON.parse(tierArg):['ground','ring','flyover'];
if(!Array.isArray(requiredTiers)||new Set(requiredTiers).size!==requiredTiers.length||requiredTiers.some(x=>!/^[-\w]+$/.test(x)))throw Error('Invalid pose tier inventory');
const {chromium}=createRequire(path.join(frontend,'package.json'))('playwright-core');
fs.mkdirSync(out,{recursive:true});
const report={status:'FAIL',cameras:[],poses:[],errors:[],externalRequests:[],cameraInteraction:null,failedRequests:[],transportRetries:[],attempts:[],renderer:'ecef-3d-only'};
const write=()=>{const tmp=path.join(out,'browser_qa.json.tmp');fs.writeFileSync(tmp,JSON.stringify(report,null,2));fs.renameSync(tmp,path.join(out,'browser_qa.json'));};
const candidates=[
 process.env.REFLUX_BROWSER,
 process.env['ProgramFiles(x86)']&&path.join(process.env['ProgramFiles(x86)'],'Microsoft/Edge/Application/msedge.exe'),
 process.env.ProgramFiles&&path.join(process.env.ProgramFiles,'Microsoft/Edge/Application/msedge.exe'),
 process.env.ProgramFiles&&path.join(process.env.ProgramFiles,'Google/Chrome/Application/chrome.exe'),
 process.env.LOCALAPPDATA&&path.join(process.env.LOCALAPPDATA,'Google/Chrome/Application/chrome.exe'),
 '/usr/bin/chromium','/usr/bin/google-chrome'
].filter(Boolean);
const executablePath=candidates.find(p=>fs.existsSync(p));
const base=new URL(url).origin;
const hardwareRequired=process.env.REFLUX_HARDWARE_WEBGL!=='0';
const glArgs=hardwareRequired?[]:['--use-angle=swiftshader','--enable-unsafe-swiftshader'];
report.hardwareRequired=hardwareRequired;
let browser, page, ctx, diagnostics, pageUses=0;
async function drop(){
 const c=ctx;ctx=null;page=null;pageUses=0;
 if(c)await c.close().catch(()=>{});
}
async function ensureBrowser(){
 if(browser?.isConnected())return;
 browser=await chromium.launch({executablePath,headless:true,args:['--enable-webgl','--ignore-gpu-blocklist',...glArgs,'--disable-background-networking'],timeout:45000});
}
function timed(fn,label,ms=90000){
 let timer;
 return Promise.race([Promise.resolve().then(fn),new Promise((_,reject)=>timer=setTimeout(()=>reject(Error('QA_TIMEOUT '+label)),ms))]).finally(()=>clearTimeout(timer));
}
async function newPage(firstCamera){
 await drop();await ensureBrowser();
 diagnostics={errors:[],failedRequests:[],externalRequests:[]};
 const local=diagnostics;
 ctx=await browser.newContext({viewport:{width:1440,height:900},deviceScaleFactor:1});
 page=await ctx.newPage();
 page.on('pageerror',e=>local.errors.push(String(e)));
 page.on('console',m=>{if(m.type()==='error')local.errors.push(m.text());});
 page.on('requestfailed',r=>local.failedRequests.push({url:r.url(),error:r.failure()?.errorText||'unknown'}));
 page.on('response',r=>{if(r.status()>=400)local.errors.push(`${r.status()} ${r.url()}`);});
 page.on('crash',()=>local.errors.push('BROWSER_PAGE_CRASH'));
 await page.route('**/*',route=>{const u=route.request().url();if(u.startsWith('data:')||u.startsWith('blob:')||u.startsWith(base+'/'))return route.continue();local.externalRequests.push(u);return route.abort();});
 const target=new URL(url);target.searchParams.set('qa','1');target.searchParams.set('camera',firstCamera);
 await page.goto(target.href,{waitUntil:'load',timeout:60000});
 await page.waitForFunction(()=>window.refluxPreview&&(window.refluxPreview.status().ready||window.refluxPreview.status().error),null,{timeout:120000});
 const gpu=await page.evaluate(()=>window.refluxPreview.gpuInfo());
 report.gpu=gpu;
 if(hardwareRequired&&(!gpu?.renderer||/swiftshader|llvmpipe|software/i.test(gpu.renderer)))throw Error('Hardware WebGL required: '+JSON.stringify(gpu));
 await page.evaluate(()=>window.refluxPreview.qa());
}
async function getStatus(){
 return timed(()=>page.evaluate(async()=>({status:await window.refluxPreview.settle(),pixels:window.refluxPreview.pixels()})),'settle',65000);
}
function validate(s,pixels,id){
 if(s.error||s.errors.length||!s.ready||s.pending||s.loaded!==s.wanted||!s.triangles)throw Error(id+' invalid renderer state '+JSON.stringify(s));
 if(pixels.colors<5||(!['CAM09','CAM10'].includes(id)&&pixels.dark_pixels<4))throw Error(id+' blank or missing road pixels '+JSON.stringify(pixels));
 if(diagnostics.errors.length||diagnostics.externalRequests.length)throw Error('Browser diagnostics: '+JSON.stringify(diagnostics));
}
function permanent(error){
 // Data corruption, missing assets and foreign requests are not retryable.
 return /Tile format|Tile origin\/radius|Nonfinite tile vertex|Tile index out of range|Unknown camera|missing tier|HTTP 4\d\d|externalRequests":\["|Invalid camera inventory/i.test(error);
}
async function capture(name){
 const tmp=path.join(out,name+'.tmp.png'),dest=path.join(out,name+'.png');
 await page.screenshot({path:tmp,timeout:45000});
 if(fs.statSync(tmp).size<=2000)throw Error('Screenshot too small '+name);
 fs.renameSync(tmp,dest);
}
async function item(kind,id,work,firstCamera=id){
 // A fresh context every 8 items bounds GPU memory. Fatal render errors
 // recreate the context rather than asking a stopped Cesium loop to render.
 for(let attempt=1;attempt<=3;attempt++){
  const started=Date.now();
  try{
   const fresh=!page||page.isClosed()||pageUses>=8;
   if(fresh)await newPage(firstCamera);
   const result=await work(fresh);
   if(diagnostics.errors.length||diagnostics.externalRequests.length)throw Error('Browser diagnostics: '+JSON.stringify(diagnostics));
   const s=await page.evaluate(()=>window.refluxPreview.status());
   if(s.error||s.errors.length)throw Error('Final renderer diagnostics '+JSON.stringify(s));
   report.transportRetries.push(...(s.transportRetries||[]));
   report.failedRequests.push(...diagnostics.failedRequests);
   diagnostics.failedRequests.length=0;
   report.attempts.push({kind,id,attempt,status:'PASS',elapsed_ms:Date.now()-started});
   pageUses++;
   return result;
  }catch(e){
   const error=String(e.stack||e),diag=diagnostics||{errors:[],externalRequests:[],failedRequests:[]};
   report.attempts.push({kind,id,attempt,status:'FAIL',error,diagnostics:JSON.parse(JSON.stringify(diag)),elapsed_ms:Date.now()-started});
   // Preserve error evidence even if a subsequent clean attempt succeeds.
   // Foreign traffic is forbidden, including on failed attempts.
   if(diag.externalRequests.length)report.externalRequests.push(...diag.externalRequests);
   write();
   console.warn('[QA RETRY]',kind,id,attempt,String(e.message||e).slice(0,240));
   await drop();
   if(attempt===3||permanent(error)||diag.externalRequests.length)throw e;
  }
 }
 throw Error('Unreachable retry state');
}
try{
 if(!executablePath)throw Error('No installed Edge/Chrome; set REFLUX_BROWSER to local browser path');
 report.browser=executablePath;report.webglMode=glArgs.length?'software':'hardware';
 // Read authoritative inventory over the same local server. Do not rely
 // on the DOM of a crashed page to decide how many tests must pass.
 const manifestResponse=await fetch(new URL('/scene/scene.json',base),{signal:AbortSignal.timeout(30000)});
 if(!manifestResponse.ok)throw Error('Scene inventory HTTP '+manifestResponse.status);
 const manifest=await manifestResponse.json();
 const cameraIds=manifest.cameras.map(x=>x.id);
 if(cameraIds.length<3||new Set(cameraIds).size!==cameraIds.length||cameraIds.some(x=>!/^[-\w]+$/.test(x))||!cameraIds.includes('CAM03'))throw Error('Invalid camera inventory');
 report.expected={revision:manifest.revision,cameras:cameraIds,poses:requiredTiers};
 for(const id of cameraIds){
  const row=await item('camera',id,async fresh=>{
   const start=Date.now();
   if(!fresh)await timed(()=>page.evaluate(id=>window.refluxPreview.camera(id),id),'camera '+id);
   const {status:s,pixels}=await getStatus();validate(s,pixels,id);
   await capture(id);
   return {id,tiles:s.loaded,triangles:s.triangles,layers:s.layers,pixels,elapsed_ms:Date.now()-start};
  });
  report.cameras.push(row);write();
  console.log('[CAMERA PASS]',id,row.tiles,row.triangles);
 }
 report.cameraInteraction=await item('interaction','CAM03',async fresh=>{
  if(!fresh)await timed(()=>page.evaluate(()=>window.refluxPreview.camera('CAM03')),'interaction camera');
  const pose=()=>page.evaluate(()=>window.refluxPreview.cameraPose());
  const moved=(a,b)=>Math.hypot(...a.position.map((x,i)=>x-b.position[i]))>.01||Math.hypot(...a.direction.map((x,i)=>x-b.direction[i]))>.001;
  const results={};
  for(const [action,key] of [['orbit','q'],['pan','d'],['zoom','w']]){
   const a=await pose();await page.keyboard.press(key);await page.waitForTimeout(100);results[action]=moved(a,await pose());
  }
  if(!results.orbit||!results.pan||!results.zoom)throw Error('camera controls did not move camera');
  const {status:s,pixels}=await getStatus();validate(s,pixels,'CAM03');
  return results;
 },'CAM03');write();
 for(const tier of requiredTiers){
  const row=await item('pose',tier,async()=>{
   await timed(()=>page.evaluate(tier=>window.refluxPreview.frameForTier(tier),tier),'pose '+tier);
   await page.waitForTimeout(500);
   const {status:s,pixels}=await getStatus();validate(s,pixels,tier);
   if(!s.poses.length||s.poses.some(p=>!Number.isFinite(p.error_m)||p.error_m>.02))throw Error('rendered pose mismatch '+tier);
   await capture('POSE_'+tier);
   return {tier,vehicles:s.vehicles,max_ecef_error_m:Math.max(...s.poses.map(p=>p.error_m)),poses:s.poses,pixels};
  },'CAM03');
  report.poses.push(row);write();console.log('[POSE PASS]',tier,row.vehicles);
 }
 if(report.externalRequests.length||report.cameras.length!==cameraIds.length||report.poses.length!==requiredTiers.length)throw Error('QA evidence incomplete');
 report.status='PASS';
}catch(e){report.errors.push(String(e.stack||e));console.error(e);process.exitCode=1;}
finally{await drop();if(browser)await browser.close().catch(()=>{});write();}
