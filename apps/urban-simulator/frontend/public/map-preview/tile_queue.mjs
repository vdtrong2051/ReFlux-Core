// Shared scheduler across camera epochs. Does not drop required tiles.
export class TileQueue {
 constructor({limit=4,maxBytes=32*1024*1024}={}) {
  if(!Number.isInteger(limit)||limit<1||!Number.isFinite(maxBytes)||maxBytes<1)throw Error('Invalid queue budget');
  this.limit=limit;this.maxBytes=maxBytes;this.active=0;this.bytes=0;this.peakActive=0;this.peakBytes=0;
  this.epoch=0;this.pending=[];this.controller=new AbortController();this.cancelled=0;this.completed=0;
 }
 begin(){
  this.controller.abort();this.controller=new AbortController();this.epoch++;
  for(const x of this.pending.splice(0)){this.cancelled++;x.resolve(null);}
  return this.epoch;
 }
 schedule(epoch,estimate,run){
  if(epoch!==this.epoch)return Promise.resolve(null);
  if(!Number.isFinite(estimate)||estimate<1||estimate>this.maxBytes)
   return Promise.reject(Error('Tile exceeds configured in-flight byte budget'));
  return new Promise((resolve,reject)=>{
   this.pending.push({epoch,estimate,run,resolve,reject,signal:this.controller.signal});this.pump();
  });
 }
 pump(){
  while(this.active<this.limit&&this.pending.length){
   const x=this.pending[0];
   if(x.epoch!==this.epoch){this.pending.shift();this.cancelled++;x.resolve(null);continue;}
   if(this.bytes+x.estimate>this.maxBytes)return;
   this.pending.shift();this.active++;this.bytes+=x.estimate;
   this.peakActive=Math.max(this.active,this.peakActive);this.peakBytes=Math.max(this.bytes,this.peakBytes);
   Promise.resolve().then(()=>{
    if(x.signal.aborted)return null;
    return x.run(x.signal);
   }).then(value=>{
    if(x.epoch!==this.epoch||x.signal.aborted){this.cancelled++;x.resolve(null);}
    else{this.completed++;x.resolve(value);}
   },err=>{
    if(x.epoch!==this.epoch||x.signal.aborted){this.cancelled++;x.resolve(null);}
    else x.reject(err);
   }).finally(()=>{this.active--;this.bytes-=x.estimate;this.pump();});
  }
 }
 status(){return {active:this.active,bytes:this.bytes,queued:this.pending.length,peakActive:this.peakActive,peakBytes:this.peakBytes,cancelled:this.cancelled,completed:this.completed};}
}
export function estimateTileBytes(tile){
 // Existing binary contract: 8-byte header, up to 3 unique vertices and
 // 3 uint32 indices per triangle. Bound network bytes, not GPU allocations.
 if(!Number.isSafeInteger(tile.triangles)||tile.triangles<=0)throw Error('Invalid tile triangle inventory');
 return 8+48*tile.triangles;
}
