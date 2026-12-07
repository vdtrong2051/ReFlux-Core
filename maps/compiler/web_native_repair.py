"""Candidate correction: source-backed elevations for native lanes on steep edges.
Never edits the accepted package. Review and native revalidation required.
"""
import argparse, json, math, re, xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
from pyproj import Transformer
from .web_audit import points,grade,way
def shape(p):return ' '.join(','.join(f'{v:.5f}' for v in x) for x in p)
def project(p,segments):
    a,b=segments;d=b-a;den=(d[:,:2]**2).sum(1)
    out=[]
    for v in p:
        t=np.clip(((v[:2]-a[:,:2])*d[:,:2]).sum(1)/np.maximum(den,1e-12),0,1)
        q=a+t[:,None]*d;dist=((v[:2]-q[:,:2])**2).sum(1)
        j=int(dist.argmin());out.append((q[j,2],math.sqrt(dist[j])))
    return np.array(out)
def candidate(folder,out):
    folder,out=Path(folder),Path(out);out.mkdir(parents=True,exist_ok=True)
    r=ET.parse(folder/'network.net.xml');net=r.getroot();loc=net.find('location').attrib
    tr=Transformer.from_crs(4326,loc['projParameter'],always_xy=True);offset=np.array(list(map(float,loc['netOffset'].split(','))))
    canonical=json.loads((folder/'canonical.json').read_text(encoding='utf-8'))
    ways={}
    for w in canonical['ways']:
        a=np.array(w['coordinates']);x,y=tr.transform(a[:,0],a[:,1]);ways[str(w['source_way'])]=np.c_[x+offset[0],y+offset[1],a[:,2]]
    changed=[];unresolved=[];lanes={};before={}
    for e in net.findall('edge'):
        for l in e.findall('lane'):
            p=np.array(points(l.get('shape')));lanes[l.get('id')]=(l,p)
            before[l.get('id')]=grade(p)
    for e in net.findall('edge'):
        ls=e.findall('lane')
        if e.get('function','normal')!='normal' or not any(before[l.get('id')]>.09 for l in ls):continue
        ids={way(e.get('id'))}
        for l in ls:
            for q in l.findall('param'):
                if q.get('key')=='origId':ids.update(q.get('value','').split())
        seg=[ways[i] for i in ids if i in ways]
        if not seg:continue
        ss=(np.concatenate([p[:-1] for p in seg]),np.concatenate([p[1:] for p in seg]))
        # Project the centreline, then propagate identical elevations to lane
        # samples of equal index. Keep native x/y, lane length and IDs.
        changes=[]
        for l in ls:
            p=lanes[l.get('id')][1];q=project(p,ss)
            if q[:,1].max()>max(25,2*len(ls)*3.2):break
            new=p.copy();new[:,2]=q[:,0]
            # Fixed terminal elevations preserve the native junction connection.
            # Feasible bound via forward/backward slope envelopes.
            ds=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
            if abs(p[-1,2]-p[0,2])>.09*ds[-1]+1e-6:break
            lo=np.maximum(p[0,2]-.09*ds,p[-1,2]-.09*(ds[-1]-ds))
            hi=np.minimum(p[0,2]+.09*ds,p[-1,2]+.09*(ds[-1]-ds))
            new[:,2]=np.clip(new[:,2],lo,hi)
            for i in range(1,len(new)-1):
                g=.0899*(ds[i]-ds[i-1]);new[i,2]=np.clip(new[i,2],new[i-1,2]-g,new[i-1,2]+g)
            for i in range(len(new)-2,0,-1):
                g=.0899*(ds[i+1]-ds[i]);new[i,2]=np.clip(new[i,2],new[i+1,2]-g,new[i+1,2]+g)
            new[0,2]=p[0,2];new[-1,2]=p[-1,2]
            if grade(new)>.091 or np.max(abs(new[:,2]-p[:,2]))>2.0:break
            changes.append((l,p,new))
        if len(changes)!=len(ls):continue
        if max(grade(n) for _,_,n in changes)>=max(grade(p) for _,p,_ in changes):continue
        for l,p,n in changes:
            l.set('shape',shape(n));changed.append(dict(lane=l.get('id'),before=grade(p),after=grade(n),max_delta=float(max(abs(n[:,2]-p[:,2])))))
        # Match edge shape with the same source profile, but never activate a
        # candidate before clearance and SUMO native checks.
        if e.get('shape'):
            p=np.array(points(e.get('shape')));q=project(p,ss)
            if q[:,1].max()<=25:
                p[:,2]=q[:,0];e.set('shape',shape(p))
    for e in net.findall('edge'):
        for l in e.findall('lane'):
            g=grade(points(l.get('shape')))
            if g>.09:unresolved.append(dict(lane=l.get('id'),grade=g,edge=e.get('id')))
    r.write(out/'network.candidate.net.xml',encoding='utf-8',xml_declaration=True)
    result=dict(status='CANDIDATE_NOT_ACTIVATED',steep_before=int(sum(g>.09 for g in before.values())),steep_after=len(unresolved),changes=changed,unresolved=unresolved,scope='Preserved native IDs/XY/connection endpoints; clearance, internal connectors and native SUMO not yet accepted')
    (out/'repair.json').write_text(json.dumps(result,indent=2,default=lambda x:x.item()),encoding='utf-8');return result
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    for k in ('m01','m02','m03','m04'):
        r=candidate(a.data/k,a.out/k);print(k,r['steep_before'],r['steep_after'],len(r['changes']),flush=True)
if __name__=='__main__':main()
