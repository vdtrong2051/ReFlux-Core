import {createRequire} from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
const [url,out,frontend]=process.argv.slice(2);
const {chromium}=createRequire(path.join(frontend,'package.json'))('playwright-core');
if(!url||!out)throw Error('usage: qa-map-preview.mjs URL OUTPUT');
fs.mkdirSync(out,{recursive:true});
const report={status:'FAIL',cameras:[],poses:[],errors:[],externalRequests:[],cameraInteraction:null,failedRequests:[],transportRetries:[]};
const candidates=[
 process.env.REFLUX_BROWSER,
 process.env['ProgramFiles(x86)']&&path.join(process.env['ProgramFiles(x86)'],'Microsoft/Edge/Application/msedge.exe'),
 process.env.ProgramFiles&&path.join(process.env.ProgramFiles,'Microsoft/Edge/Application/msedge.exe'),
 process.env.ProgramFiles&&path.join(process.env.ProgramFiles,'Google/Chrome/Application/chrome.exe'),
 process.env.LOCALAPPDATA&&path.join(process.env.LOCALAPPDATA,'Google/Chrome/Application/chrome.exe'),
 '/usr/bin/chromium','/usr/bin/google-chrome'
].filter(Boolean);
const executablePath=candidates.find(p=>fs.existsSync(p));
let browser;
try{
 if(!executablePath)throw Error('No installed Edge/Chrome; set REFLUX_BROWSER to local browser path');
 report.browser=executablePath;
 const glArgs=process.env.REFLUX_HARDWARE_WEBGL==='1'?[]:['--use-angle=swiftshader','--enable-unsafe-swiftshader'];
 report.webglMode=glArgs.length?'software':'hardware';
 browser=await chromium.launch({executablePath,headless:true,args:['--enable-webgl','--ignore-gpu-blocklist',...glArgs,'--disable-background-networking'],timeout:45000});
 const page=await browser.newPage({viewport:{width:1440,height:900},deviceScaleFactor:1});
 page.on('pageerror',e=>report.errors.push(String(e)));
 page.on('console',m=>{if(m.type()==='error')report.errors.push(m.text());});
 page.on('requestfailed',r=>{report.failedRequests.push({url:r.url(),error:r.failure()?.errorText||'unknown'});});
 page.on('response',r=>{if(r.status()>=400)report.errors.push(`${r.status()} ${r.url()}`);});
 const base=new URL(url).origin;
 await page.route('**/*',route=>{const u=route.request().url();if(u.startsWith('data:')||u.startsWith('blob:')||u.startsWith(base+'/'))return route.continue();report.externalRequests.push(u);return route.abort();});
 await page.goto(url,{waitUntil:'load',timeout:60000});
 await page.waitForFunction(()=>window.refluxPreview&&(window.refluxPreview.status().ready||window.refluxPreview.status().error),null,{timeout:120000});
 await page.evaluate(()=>window.refluxPreview.qa());
 const getStatus=()=>page.evaluate(async()=>({status:await window.refluxPreview.settle(),pixels:window.refluxPreview.pixels()}));
 function validate(s,pixels,id){
  if(s.error||s.errors.length||!s.ready||s.pending||s.loaded!==s.wanted||!s.triangles)throw Error(id+' invalid renderer state '+JSON.stringify(s));
  if(pixels.colors<5||(!['CAM09','CAM10'].includes(id)&&pixels.dark_pixels<4))throw Error(id+' blank or missing road pixels '+JSON.stringify(pixels));
 }
 const cameraIds=await page.locator('#camera option').evaluateAll(els=>els.map(e=>e.value));
 if(cameraIds.length<10||new Set(cameraIds).size!==cameraIds.length)throw Error('Invalid camera inventory');
 for(const id of cameraIds){
  const start=Date.now();
  await page.evaluate(id=>window.refluxPreview.camera(id),id);
  const {status:s,pixels}=await getStatus();validate(s,pixels,id);
  await page.screenshot({path:path.join(out,id+'.png'),timeout:30000});
  report.cameras.push({id,tiles:s.loaded,triangles:s.triangles,layers:s.layers,pixels,elapsed_ms:Date.now()-start});
  console.log('[CAMERA PASS]',id,s.loaded,s.triangles);
 }
 // Verify input controls change the actual camera, not just button state.
 await page.evaluate(()=>window.refluxPreview.camera('CAM03'));
 const pose=()=>page.evaluate(()=>window.refluxPreview.cameraPose());
 const moved=(a,b)=>Math.hypot(...a.position.map((x,i)=>x-b.position[i]))>.01||Math.hypot(...a.direction.map((x,i)=>x-b.direction[i]))>.001;
 report.cameraInteraction={};
 for(const [action,key] of [['orbit','q'],['pan','d'],['zoom','w']]){
  const a=await pose();await page.keyboard.press(key);await page.waitForTimeout(100);report.cameraInteraction[action]=moved(a,await pose());
 }
 if(!report.cameraInteraction.orbit||!report.cameraInteraction.pan||!report.cameraInteraction.zoom)throw Error('camera controls did not move camera');
 for(const tier of ['ground','ring','flyover']){
  await page.evaluate(tier=>window.refluxPreview.frameForTier(tier),tier);
  await page.waitForTimeout(500);
  const {status:s,pixels}=await getStatus();validate(s,pixels,tier);
  if(!s.poses.length||s.poses.some(p=>p.error_m>.02))throw Error('rendered pose mismatch '+tier);
  await page.screenshot({path:path.join(out,'POSE_'+tier+'.png'),timeout:30000});
  report.poses.push({tier,vehicles:s.vehicles,max_ecef_error_m:Math.max(...s.poses.map(p=>p.error_m)),poses:s.poses,pixels});
  console.log('[POSE PASS]',tier,s.vehicles);
 }
 if(report.errors.length||report.externalRequests.length)throw Error('browser errors or external requests: '+JSON.stringify(report.errors.slice(0,8)));
 report.transportRetries=await page.evaluate(()=>window.refluxPreview.status().transportRetries||[]);
 report.status='PASS';
}catch(e){report.errors.push(String(e.stack||e));console.error(e);process.exitCode=1;}
finally{if(browser)await browser.close();fs.writeFileSync(path.join(out,'browser_qa.json'),JSON.stringify(report,null,2));}
