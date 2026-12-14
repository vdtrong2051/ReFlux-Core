import assert from 'node:assert/strict';
import {TileQueue,estimateTileBytes} from '../public/map-preview/tile_queue.mjs';
const delay=ms=>new Promise(r=>setTimeout(r,ms));
const q=new TileQueue({limit:4,maxBytes:4096});
let staleLoads=0,started=0,aborted=0;
function task(signal){started++;return new Promise((resolve,reject)=>{
 const timer=setTimeout(()=>resolve('tile'),10);
 signal.addEventListener('abort',()=>{clearTimeout(timer);aborted++;reject(Error('aborted'));},{once:true});
});}
let e=q.begin();const old=Array.from({length:100},()=>q.schedule(e,1024,task));
await delay(1);e=q.begin();const current=Array.from({length:80},()=>q.schedule(e,1024,task));
const r=await Promise.all(old);assert(r.every(x=>x===null));
assert((await Promise.all(current)).every(x=>x==='tile'));
await delay(1);assert.equal(q.status().active,0);
assert(q.peakActive<=4);assert(q.peakBytes<=4096);assert.equal(q.cancelled,100);
assert.equal(q.completed,80);assert.equal(started,84);
await assert.rejects(q.schedule(e,4097,task),/byte budget/);
await assert.rejects(q.schedule(e,1,()=>{throw Error('tile corrupt')}),/tile corrupt/);
assert.equal(estimateTileBytes({triangles:20}),968);
console.log(JSON.stringify({status:'PASS',oldRequests:100,newRequests:80,actualStarted:started,aborted,...q.status()}));
