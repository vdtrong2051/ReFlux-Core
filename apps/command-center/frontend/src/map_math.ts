import {type ObserverMap,toLocal} from './contracts.ts';
export type Camera={x:number;y:number;scale:number};
export type XY=[number,number];
export type Size={w:number;h:number;dpr:number};
export function fit(m:ObserverMap,w:number,h:number):Camera{let x1=Infinity,y1=Infinity,x2=-Infinity,y2=-Infinity;for(const l of m.canonical.lanes)for(const p of l.geometry){const [x,y]=toLocal(p,m);x1=Math.min(x,x1);x2=Math.max(x,x2);y1=Math.min(y,y1);y2=Math.max(y,y2);}if(!Number.isFinite(x1))return{x:0,y:0,scale:1};return{x:(x1+x2)/2,y:(y1+y2)/2,scale:Math.max(.015,Math.min(12,(Math.max(80,w-64))/Math.max(1,x2-x1),(Math.max(80,h-64))/Math.max(1,y2-y1)))};}
export function screen(p:XY,c:Camera,s:Size):XY{return[(p[0]-c.x)*c.scale+s.w/2,(p[1]-c.y)*c.scale+s.h/2];}
export function world(p:XY,c:Camera,s:Size):XY{return[(p[0]-s.w/2)/c.scale+c.x,(p[1]-s.h/2)/c.scale+c.y];}
export function zoom(c:Camera,s:Size,anchor:XY,factor:number):Camera{const point=world(anchor,c,s),scale=Math.max(.015,Math.min(30,c.scale*factor));return{x:point[0]-(anchor[0]-s.w/2)/scale,y:point[1]-(anchor[1]-s.h/2)/scale,scale};}
export function distSegment(p:XY,a:XY,b:XY):number{const dx=b[0]-a[0],dy=b[1]-a[1],t=Math.max(0,Math.min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy||1)));return Math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy);}
