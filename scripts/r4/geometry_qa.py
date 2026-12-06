"""Read-only all-map R4 mesh QA and confidence-aware conflict ledgers.

Native network remains authoritative. Unknown physical cases remain unresolved,
and short native offset reversals are reported separately from render validity.
"""
import argparse, collections, json, math, re, sys, time
from pathlib import Path
import xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend')]
from geometry_pipeline.network import read_network
from geometry_pipeline.mesh import build_geometry,strip
from shapely.geometry import Polygon
from shapely.ops import unary_union

MAPS={'m01':'dn-urban-arterial','m02':'dn-hoaxuan-construction','m03':'dn-hanriver-event','m04':'dn-tuyloan-incident'}
def read(p):return json.loads(p.read_text(encoding='utf8'))
def write(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def run(native,reconstructed,out):
    reports={}
    for key,mid in MAPS.items():
        start=time.monotonic();folder=native/key;g=read(reconstructed/key/'source_graph.json');c=read(reconstructed/key/'contract.json');r=read(reconstructed/key/'RECONSTRUCTION.json')
        n=read_network(folder/'network.net.xml',mid,'r4');geometry=build_geometry(n)
        native_bends=[];areas=[];degenerate=0;bad_normals=0;triangles=0
        for lane in n.map.lanes:
            if n.map.road_index[lane.road_id].internal:continue
            try:strip(lane.geometry.points,lane.width_m)
            except ValueError as exc:
                source=g['edges'][lane.road_id]
                ts=strip(lane.geometry.points,lane.width_m,bounded_joins=True,union_overlap=True);polys=[Polygon([p[:2] for p in t]) for t in ts]
                native_bends.append({'lane_id':lane.lane_id,'reason':str(exc),'native_points':lane.geometry.points,'source_points':source['xy'],'source_ways':source['ways'],'source_length_m':source['length'],'render_method':'BOUNDED_BEVEL_FLAT_UNION','triangle_area_sum_m2':sum(p.area for p in polys),'surface_union_area_m2':unary_union(polys).area,'classification':'NATIVE_OFFSET_REVERSAL_ON_SHORT_SOURCE_EDGE','physical_status':'NOT_MEASURABLE','native_geometry_changed':False,'remaining_risk':'Native offset hairpin remains authoritative, with render-only polygon union removing double asphalt; source centreline is monotonic. Native shape is not physically verified.'})
        for surface in geometry['surfaces']:
            vs=surface['vertices'];ns=surface['normals'];triangles+=len(vs)//3
            bad_normals+=sum(not all(math.isfinite(v) for v in p) or abs(math.dist(p,(0,0,0))-1)>1e-5 or p[1]<=0 for p in ns)
            for i in range(0,len(vs),3):
                a,b,d=vs[i:i+3];area=abs((b[0]-a[0])*(d[2]-a[2])-(b[2]-a[2])*(d[0]-a[0]))/2
                if not math.isfinite(area) or area<=1e-8:degenerate+=1
        incident=collections.defaultdict(list)
        for eid,e in g['edges'].items():
            for node in (e['from'],e['to']):incident[node].append(eid)
        mixed=[]
        for node in r['vertical']['mixed_level_nodes_without_link']:
            edges=incident[node];incoming=[k for k in edges if g['edges'][k]['to']==node];outgoing=[k for k in edges if g['edges'][k]['from']==node]
            transitions=[{'from':a,'to':b,'levels':[g['edges'][a]['level'],g['edges'][b]['level']]} for a in incoming for b in g.get('adjacency',{}).get(a,[]) if b in outgoing and g['edges'][a]['level']!=g['edges'][b]['level']]
            mixed.append({'node_id':node,'incident_edges':edges,'levels':sorted({g['edges'][k]['level'] for k in edges}),'cross_level_source_movements':transitions,'classification':'SOURCE_LEVEL_TRANSITION_WITHOUT_LINK_TAG' if transitions else 'SHARED_NODE_WITHOUT_CROSS_LEVEL_MOVEMENT','status':'INFERRED_REQUIRES_STRUCTURE_EVIDENCE','reason':'Layer change at a source endpoint does not itself prove an illegal crossing or a ramp. No connection added or removed.'})
        warnings=[]
        for line in (folder/'netconvert.log').read_text(encoding='utf8',errors='replace').splitlines():
            if 'Warning:' not in line:continue
            text=line.split('Warning:',1)[1].strip();low=text.lower()
            category='TURNAROUND' if 'turnaround' in low or 'turn-around' in low else 'INTERSECTING_TURNS' if 'intersecting' in low else 'NATIVE_TURN_SPEED_REDUCTION' if 'speed of' in low and 'reduced' in low else 'SHARP_RADIUS' if 'sharp turn' in low else 'SHARP_SOURCE_ANGLE' if 'found angle' in low else 'DISCONNECTED_ENDPOINT' if 'not connected' in low else 'OTHER'
            status='UNRESOLVED_NATIVE_WARNING';rationale='Native contract equality/locked OD proves connectivity only; warning retained for engineering review, not suppressed.'
            if category=='NATIVE_TURN_SPEED_REDUCTION':
                status='TECHNICAL_MITIGATION_PRESENT';rationale='SUMO retains the movement and reduces connection speed to account for the generated turning radius. Not evidence of physical turning geometry; no suppression or speed override.'
            elif category=='DISCONNECTED_ENDPOINT':
                match=re.search(r"(?:Edge|Lane) '([^']+)'",text);eid=match[1] if match else None
                if eid and eid not in g['edges']:eid=eid.rsplit('_',1)[0]
                if eid in g['edges'] and not g.get('adjacency',{}).get(eid):
                    status='SOURCE_GRAPH_TERMINAL';rationale='Source graph has no outgoing movement for this directed edge. Native dead end preserved; no speculative turnaround or connection added.'
            warnings.append({'message':text,'category':category,'status':status,'rationale':rationale})
        # Lock focus inventory before any future visual checking. Includes all structures/events.
        event_edges={a['lane_id'].rsplit('_',1)[0] for p in (folder/'events').glob('*/plan.json') for a in read(p)['actions']}
        structures={k for k,e in g['edges'].items() if set(e.get('flags',[]))&{'is_bridge','is_tunnel','is_link'}}
        priority=sorted(g['edges'],key=lambda k:(k not in event_edges,k not in structures,not bool(g['edges'][k].get('name')), -g['edges'][k]['length'],k))
        focus=[{'edge_id':k,'name':g['edges'][k].get('name'),'flags':g['edges'][k].get('flags',[]),'reason':'event' if k in event_edges else 'structure' if k in structures else 'named priority corridor','visual_status':'NOT_RUN'} for k in priority[:40]]
        row={'map_id':mid,'revision':'r4','status':'TECHNICAL_PASS' if not degenerate and not bad_normals else 'FAIL','surface_count':len(geometry['surfaces']),'triangle_count':triangles,'degenerate_triangles':degenerate,'bad_normals':bad_normals,'skipped_degenerate_junctions':geometry['skipped_degenerate_junctions'],'render_junction_repairs':geometry.get('render_junction_repairs',[]),'native_bends':native_bends,'physical_status':'NOT_MEASURABLE','elapsed_s':time.monotonic()-start}
        write(out/key/'GEOMETRY_QA.json',row);write(out/key/'WIDTH_CONFLICT_LEDGER.json',[{**v,'status':'INFERRED_CONFLICT_RETAINED','resolution':'Source width/count is outside disclosed modeling envelope; explicit class prior retained, not a physical correction.'} for v in r['width_count_conflicts']]);write(out/key/'STRUCTURE_NODE_LEDGER.json',mixed);write(out/key/'NETCONVERT_WARNING_LEDGER.json',warnings);write(out/key/'FOCUS_INVENTORY.json',{'focus':focus,'all_structure_edges':sorted(structures),'all_event_edges':sorted(event_edges),'status':'LOCKED_BEFORE_VISUAL_REVIEW'})
        reports[key]=row;print(key,row['status'],len(geometry['surfaces']),len(mixed),len(warnings),flush=True)
    write(out/'GEOMETRY_SUMMARY.json',reports);return reports
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--native',type=Path,required=True);p.add_argument('--reconstructed',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();run(a.native,a.reconstructed,a.out)
