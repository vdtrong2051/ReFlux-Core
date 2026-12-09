// Same locked Playwright and Edge browser as REBUILD-B. Static R1 only.
import {chromium} from 'playwright-core';
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
const [out,url]=process.argv.slice(2);
mkdirSync(out,{recursive:true});
const report={status:'RUNNING',mode:'R1_STATIC_REVIEW',screenshots:[],page_errors:[],http_errors:[],external_requests:[],simulation_requests:[],camera_checks:[],layer_checks:[],console_errors:[],texture_requests:[]};let browser,page;
const save=()=>writeFileSync(join(out,'R1_BROWSER_ACCEPTANCE.json'),JSON.stringify(report,null,2));
try{
 const opts={headless:false,args:['--disable-extensions','--disable-background-networking','--disable-sync','--no-first-run']};
 if(process.env.REFLUX_R1_CHROMIUM){opts.executablePath=process.env.REFLUX_R1_CHROMIUM;opts.headless=true;}else opts.channel='msedge';
 browser=await chromium.launch(opts);
 page=await browser.newPage({viewport:{width:1600,height:1000},deviceScaleFactor:1});
 const origin=new URL(url).origin;
 await page.route('**/*',route=>{const u=route.request().url();if(u.startsWith(origin+'/')||u.startsWith('blob:')||u.startsWith('data:'))return route.continue();report.external_requests.push(u);return route.abort();});
 page.on('pageerror',e=>report.page_errors.push(String(e)));page.on('console',m=>{if(m.type()==='error')report.console_errors.push(m.text())});page.on('response',r=>{if(r.status()>=400)report.http_errors.push({url:r.url(),status:r.status()});else if(/\/assets\/visual_v2\/(asphalt|paving)_color\.jpg$/.test(r.url()))report.texture_requests.push(r.url());});page.on('request',r=>{if(/\/api\/v1\/simulation|\/ws\/simulation/.test(r.url()))report.simulation_requests.push(r.url())});page.on('websocket',w=>report.simulation_requests.push(w.url()));
 await page.goto(url,{waitUntil:'domcontentloaded',timeout:60000});
 await page.waitForFunction(()=>window.__refluxR1?.ready||window.__refluxR1?.error,{},{timeout:120000});
 const first=await page.evaluate(()=>({ready:window.__refluxR1.ready,error:window.__refluxR1.error,mode:window.__refluxR1.mode,traffic:window.__refluxR1.traffic,...window.__refluxR1.state()}));
 if(!first.ready||first.error||first.mode!=='R1_STATIC_REVIEW'||first.traffic||first.visible!==first.rendered||!first.rendered)throw Error(JSON.stringify(first));report.initial=first;report.canvas_bounds=await page.locator('.canvas canvas').first().boundingBox();if(!report.canvas_bounds)throw Error('Missing canvas bounds');
 const r2=await page.evaluate(()=>/^(R2|R3|R4)/.test(window.__refluxR1.manifest()?.revision??''));
 if(r2 && first.layers.building_conflicts)throw Error('R2 review candidates must be separated by default');
 const capture=async(name)=>{await page.waitForTimeout(600);await page.screenshot({path:join(out,name+'.png')});report.screenshots.push(name+'.png');save()};
 const extra=await page.evaluate(()=>/^(R2-Reconstruction|R3|R4)$/.test(window.__refluxR1.manifest()?.revision??''));
 const neighborhood=await page.evaluate(()=>!!window.__refluxR1.manifest()?.neighborhood_camera);
 const under=await page.evaluate(()=>!!window.__refluxR1.manifest()?.under_camera);
 for(const mode of ['overview','uav','bridge','street','side','top',...(extra?['me_nhu','hue_ramp']:[]),...(under?['under']:[]),...(neighborhood?['neighborhood']:[])]){
  const old=await page.evaluate(()=>window.__refluxR1.state().camera);await page.evaluate(m=>window.__refluxR1.camera(m),mode);const now=await page.evaluate(()=>window.__refluxR1.state().camera);const distance=Math.hypot(...now.map((v,i)=>v-old[i]));report.camera_checks.push({mode,delta_m:distance});if(mode!=='overview'&&distance<.5)throw Error('Camera failed: '+mode);await capture(mode);
 }
 // Test actual user camera navigation, not only preset camera functions.
 const canvas=page.locator('.canvas canvas').first();const box=await canvas.boundingBox();if(!box)throw Error('Canvas missing');const old=await page.evaluate(()=>window.__refluxR1.state().camera);await page.mouse.move(box.x+box.width*.55,box.y+box.height*.52);await page.mouse.wheel(0,-450);await page.waitForTimeout(850);const now=await page.evaluate(()=>window.__refluxR1.state().camera);const zoomDelta=Math.hypot(...now.map((v,i)=>v-old[i]));report.camera_checks.push({mode:'mouse-wheel',delta_m:zoomDelta});if(zoomDelta<.1)throw Error('Mouse wheel did not move camera');
 await page.evaluate(()=>window.__refluxR1.camera('top'));
 if(r2){await page.evaluate(async()=>{await window.__refluxR1.layer('building_conflicts',true);await window.__refluxR1.layer('conflict_overlay',true)});await capture('all_candidates_review');}
 await page.evaluate(async()=>{await window.__refluxR1.layer('building_conflicts',false);await window.__refluxR1.layer('conflict_overlay',true)});let s=await page.evaluate(()=>window.__refluxR1.state());report.layer_checks.push({mode:'conflicts',state:s});if(s.layers.building_conflicts||!s.layers.conflict_overlay||s.rendered!==s.visible)throw Error('Conflict layers failed');await capture('conflict_review');
 await page.evaluate(()=>window.__refluxR1.camera('uav'));
 await page.evaluate(async()=>{await window.__refluxR1.layer('dsm',true)});s=await page.evaluate(()=>window.__refluxR1.state());report.layer_checks.push({mode:'dsm',state:s});if(!s.layers.dsm||s.rendered!==s.visible)throw Error('DSM layer failed');await capture('dsm_comparison');
 await page.evaluate(async(isR2)=>{await window.__refluxR1.layer('dsm',false);await window.__refluxR1.layer('conflict_overlay',false);await window.__refluxR1.layer('building_conflicts',!isR2)},r2);if(!report.texture_requests.some(u=>u.endsWith('asphalt_color.jpg')))throw Error('No asphalt texture loaded');if(report.page_errors.length||report.http_errors.length||report.simulation_requests.length||report.external_requests.length||report.console_errors.length)throw Error('Browser/network errors in report');
 if(await page.evaluate(()=>window.__refluxR1.manifest()?.revision==='R4')){report.performance=[];for(const mode of ['uav',...(neighborhood?['neighborhood']:['street'])]){await page.evaluate(m=>window.__refluxR1.camera(m),mode);await page.waitForTimeout(400);report.performance.push({mode,...await page.evaluate(()=>window.__refluxR1.benchmark(2500)),state:await page.evaluate(()=>window.__refluxR1.state())});}report.performance_target_fps=30;}
 report.status='CAPTURE_COMPLETE_VISUAL_REVIEW_REQUIRED';report.final=await page.evaluate(()=>window.__refluxR1.state());
}catch(e){report.status='FAIL';report.error=String(e);if(page)try{await page.screenshot({path:join(out,'FAIL.png')})}catch{}process.exitCode=1;console.error(e)}finally{if(browser)await browser.close();save();console.log(report.status,join(out,'R1_BROWSER_ACCEPTANCE.json'));}
