"""Native compiler for a completed physical contract. Never inherit R2/R3 lane widths.
This module is deliberately not invoked on incomplete real-world evidence.
"""
from native_core import *
import os

def require_contract(g,contract):
    E=g['edges'];rows=contract.get('edges',{});mov=contract.get('connections',[])
    req(set(rows)==set(E),'physical contract must preserve every source edge')
    for k,v in rows.items():
        req(v.get('sources') and v.get('geometry_status')=='EVIDENCE_RECONCILED',f'missing evidence {k}')
        ls=v.get('lanes',[]);req(ls and type(ls)==list,f'unknown lane inventory {k}')
        for l in ls:
            w=l.get('width_m');cs=l.get('classes')
            req(type(w) in (int,float) and math.isfinite(w) and w>0 and cs and set(cs)<=set(E[k]['classes']),f'unknown width/permission {k}')
        req(set().union(*(set(l['classes']) for l in ls))==set(E[k]['classes']),f'edge permission conflict {k}')
        w=v.get('carriageway_width_m');req(type(w) in (int,float) and math.isfinite(w) and w>0 and sum(l['width_m'] for l in ls)<=w+1e-6,f'lanes exceed physical carriageway {k}')
    expected={(a,b,c) for a,bs in g['adjacency'].items() for b in bs for c in set(E[a]['classes'])&set(E[b]['classes'])};got=set();seen=set()
    for x in mov:
        a,b,i,j=x['from'],x['to'],x['from_lane'],x['to_lane'];req(a in E and b in g['adjacency'][a],f'unsupported movement {a}->{b}')
        req(type(i)==int and type(j)==int and 0<=i<len(rows[a]['lanes']) and 0<=j<len(rows[b]['lanes']),'invalid lane index')
        cs=set(x['classes']);req(cs and cs<=set(rows[a]['lanes'][i]['classes'])&set(rows[b]['lanes'][j]['classes']) and x.get('sources'),'movement permission or evidence')
        req((a,b,i,j) not in seen,'duplicate connection');seen.add((a,b,i,j));got.update((a,b,c) for c in cs)
    req(got==expected,'class movements differ from source graph; resolve restrictions/topology first')
    return rows,mov

def write_plain(g,contract,features,out):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);rows,mov=require_contract(g.raw,contract);signals=tls_candidates(g,features);nodes=ET.Element('nodes');edges=ET.Element('edges');connections=ET.Element('connections')
    for k,p in sorted(g.raw['nodes'].items()):ET.SubElement(nodes,'node',id=k,x=str(p[0]),y=str(p[1]),type='traffic_light' if k in signals else 'priority')
    for k,e in sorted(g.E.items()):
        v=rows[k];pts=clean(e['ll']);pts[0]=tuple(g.raw['nodes'][e['from']]);pts[-1]=tuple(g.raw['nodes'][e['to']]);ls=v['lanes'];el=ET.SubElement(edges,'edge',id=k,**{'from':e['from'],'to':e['to'],'numLanes':str(len(ls)),'speed':str(e['speed']),'priority':str(PRIORITY[e['class']]+1),'shape':shape(clean(pts)),'spreadType':'right' if k[:-1]+('b' if k[-1]=='f' else 'f') in g.E else 'center','allow':' '.join(e['classes']),'name':e['name'] or k})
        for i,l in enumerate(ls):ET.SubElement(el,'lane',index=str(i),width=str(l['width_m']),allow=' '.join(l['classes']))
        for key,val in [('reflux.segment',e['segment']),('reflux.level',e['level']),('reflux.lane_model','R4_EVIDENCE_RECONCILED')]:ET.SubElement(el,'param',key=key,value=str(val))
    for x in mov:ET.SubElement(connections,'connection',**{'from':x['from'],'to':x['to'],'fromLane':str(x['from_lane']),'toLane':str(x['to_lane']),'allow':' '.join(x['classes'])})
    for k,qs in g.G.items():
        if not qs:ET.SubElement(connections,'connection',**{'from':k})
    for file,r in [('nodes.nod.xml',nodes),('edges.edg.xml',edges),('connections.con.xml',connections)]:dump(out/file,r)

def native_compile(g,contract,features,out,sumo_home):
    out=Path(out);home=Path(sumo_home);ext='.exe' if os.name=='nt' else ''
    exe=home/'bin'/('netconvert'+ext)
    write_plain(g,contract,features,out)
    run([exe,'--node-files',out/'nodes.nod.xml','--edge-files',out/'edges.edg.xml','--connection-files',out/'connections.con.xml','--output-file',out/'network.net.xml','--proj',PROJ,'--junctions.join','false','--geometry.remove','false','--no-turnarounds','true','--no-turnarounds.tls','true','--precision','6','--precision.geo','9','--output.street-names','true','--xml-validation','never'],out/'netconvert.log',timeout=180)
    r=xml(out/'network.net.xml','net');E={e.get('id'):e for e in r.findall('edge') if not e.get('id').startswith(':') and e.get('function','normal')=='normal'};req(set(E)==set(g.E),'native edge set changed')
    for k,e in E.items():
        wanted=contract['edges'][k]['lanes'];ls=e.findall('lane');req(len(ls)==len(wanted),f'native lane count changed {k}')
        for l,w in zip(ls,wanted):req(abs(float(l.get('width'))-w['width_m'])<=1e-4 and {c for c in CLASSES if allows(l,c)}==set(w['classes']),f'native width/permission changed {k}')
    return E
