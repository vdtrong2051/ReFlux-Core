import test from 'node:test';
import assert from 'node:assert/strict';
globalThis.location={search:'?acceptance=1',protocol:'http:',host:'127.0.0.1:8767'};
const {Feed,probe}=await import('../src/transport.ts');
const ids={map_id:'m',map_revision:'1',map_hash:'a'.repeat(64),geometry_hash:'b'.repeat(64)};
const map={...ids,session_id:'s'};
function packet(tick,run='r',state='Running'){return{schema_version:1,map_identity:map,status:{state,fresh:state==='Running'||state==='Paused',session_id:'s',run_id:run,tick},frame:{...ids,source:'SUMO',kind:'render_snapshot',schema_version:1,run_id:run,tick,step_ms:100,simulation_ms:tick*100,sent_ms:Date.now(),vehicles:[],signals:[]},metrics:{run_id:run,tick,vehicle_count:0}};}
test('heartbeat preserves frame identity and receipt; paused healthy',()=>{const f=new Feed();f.commit(packet(1),map);const before=f.view.frame,at=f.view.receivedAt;f.commit({unchanged:true,status:packet(1,'r','Paused').status},map);assert.equal(f.view.frame,before);assert.equal(f.view.receivedAt,at);assert.equal(f.view.status.state,'Paused');});
test('run reset retires old run and rejects old ticks',()=>{const f=new Feed();f.commit(packet(3),map);assert.throws(()=>f.commit(packet(2),map));f.commit(packet(0,'new'),map);assert.throws(()=>f.commit(packet(4,'r'),map));assert.equal(f.view.frame.run_id,'new');});
test('gap counting and stop clear',()=>{const f=new Feed();f.commit(packet(1),map);f.commit(packet(4),map);assert.equal(f.view.browserGaps,2);f.commit({status:{state:'Connected',run_id:null,tick:null},frame:null,metrics:null},map);assert.equal(f.view.frame,null);assert.equal(f.view.metrics,null);});
test('reject mismatched map and heartbeat tick',()=>{const f=new Feed();const p=packet(1);p.frame.map_hash='wrong';assert.throws(()=>f.commit(p,map));f.commit(packet(1),map);assert.throws(()=>f.commit({unchanged:true,status:packet(2).status},map));});

test('accepted receipts are independent from canvas draws and heartbeat duplicates',()=>{probe.reset();const f=new Feed();f.commit(packet(1),map);f.commit(packet(2),map);f.commit({unchanged:true,status:packet(2,'r','Paused').status},map);f.commit(packet(2,'r','Paused'),map);assert.deepEqual(probe.receipts.map(x=>x.tick),[1,2]);assert.equal(probe.rows.length,0);assert.equal(probe.receipts[0].session,'s');assert.equal(probe.receipts[0].run,'r');probe.reset();assert.equal(probe.receipts.length,0);assert.equal(probe.interruptions.length,0);});
