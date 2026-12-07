export async function api<T=any>(path:string,body?:unknown):Promise<T>{
 const r=await fetch(path,body===undefined?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!r.ok){let s=await r.text();try{s=JSON.parse(s).detail??s}catch{}throw Error(String(s))}
 return r.json()
}
export const control=(action:string,extra:Record<string,unknown>={})=>api('/api/v1/simulation/control',{action,...extra})
