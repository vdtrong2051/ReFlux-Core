"""R61U source-preserving incremental recovery; outputs are candidates, never overwrite maps."""
from collections import Counter, defaultdict
import numpy as np
from .r61u import (SourceMatcher, scenario_envelope, EXTERNAL, PASS, via_chain, source_connection, blend_connector)
def recover_incremental(root,meta,profiles,rows,lanes,connections,restrictions,widths,complete):
    from . import r6_surface as surface
    from . import r61u_section as section
    old_status={k:r['status'] for k,r in rows.items()};attempts=Counter();proposed={};qa_lanes={}
    sections=section.validate_sections(root,meta,profiles,rows,lanes,widths,complete)
    matcher=SourceMatcher(profiles);chain_matcher=section.EndpointChains(profiles)
    attempts['joint_section_recovered']=sections['accepted']
    eligible={'SOURCE_ID_GEOMETRY_CONFLICT','MESH_SURFACE_CONFLICT','UNMAPPED','AMBIGUOUS','SPATIAL_SURFACE_PASS_ID_REVIEW'}
    for k,r in rows.items():
        l=lanes[k]
        if l['internal'] or old_status[k] not in eligible:continue
        w=scenario_envelope(l,widths,complete);attempts['external_attempted']+=1
        if len(l['points'])>3000 or l['length_m']>6000:
            attempts['bounded_long_lane_review']+=1;continue
        candidate=matcher.match(l,w) or chain_matcher.match(l,w)
        if candidate is None:continue
        # Preserve actual centerline and source direction. The vehicle envelope is a
        # separate verification contract, not a change to SUMO lane width or capacity.
        proposed[k]=candidate;qa_lanes[k]=dict(l,width_m=w+.30);attempts['external_candidate']+=1
    qa1=surface.validate_surfaces(root,meta,proposed,qa_lanes) if proposed else {'lanes_checked':0,'lanes_passed':0,'failed_lanes':[]}
    for k,r in proposed.items():
        if r['status']=='SOURCE_SURFACE_PASS':
            r['status']='UNIFIED_SURFACE_PASS';rows[k]=r;attempts['external_recovered']+=1
    # Previously verified lanes never move. Reconcile missing connectors only after
    # the exterior candidates have passed the actual road triangles.
    nexts=defaultdict(list)
    for c in connections:nexts[c['from_lane']].append(c)
    options=defaultdict(list);candidate_chains=[]
    for c in connections:
        f,t=c['from_lane'],c['to_lane'];a=rows.get(f,{});z=rows.get(t,{})
        if a.get('status') not in EXTERNAL or z.get('status') not in EXTERNAL or not c.get('via'):continue
        chain=via_chain(c,lanes,nexts)
        if not chain or all(rows[v]['status'] in PASS for v in chain):continue
        if not source_connection(matcher,a,z,restrictions):continue
        # Do not partially repair a shared connector chain with conflicting endpoints.
        if any(rows[v]['status'] in PASS for v in chain):continue
        xyz=blend_connector([lanes[v]['points'] for v in chain],a['xyz_utm49n'][-1],z['xyz_utm49n'][0]);attempts['internal_chain_attempted']+=1
        if xyz is None:continue
        staged=[]
        for v,p in zip(chain,xyz):
            l=lanes[v];w=scenario_envelope(l,widths,complete)
            if w is None:break
            dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
            r=dict(rows[v],status='INTERNAL_CANDIDATE_SURFACE_REVIEW',xyz_utm49n=p.tolist(),sumo_station_m=(dist/dist[-1]*l['length_m']).tolist(),from_lane=f,to_lane=t,model_envelope_width_m=w,recovery_method='SOURCE_JUNCTION_ENDPOINT_BLEND')
            staged.append((v,r))
        if len(staged)==len(chain):
            candidate_chains.append(tuple(chain))
            for v,r in staged:options[v].append(r)
    proposed={};qa_lanes={}
    for k,opts in options.items():
        a=opts[0];p=np.asarray(a['xyz_utm49n']);
        if any(np.asarray(o['xyz_utm49n']).shape!=p.shape or not np.allclose(o['xyz_utm49n'],p,atol=.03,rtol=0) for o in opts[1:]):continue
        proposed[k]=a;qa_lanes[k]=dict(lanes[k],width_m=a['model_envelope_width_m']+.30)
    qa2=surface.validate_surfaces(root,meta,proposed,qa_lanes) if proposed else {'lanes_checked':0,'lanes_passed':0,'failed_lanes':[]}
    complete_chains={v for ch in candidate_chains if all(k in proposed and proposed[k]['status']=='INTERNAL_SURFACE_PASS' for k in ch) for v in ch}
    for k,r in proposed.items():
        if k in complete_chains:r['status']='UNIFIED_INTERNAL_SURFACE_PASS';rows[k]=r;attempts['internal_recovered']+=1
    # Old pass rows stay byte-for-byte semantically unchanged; rejected candidates are discarded.
    assert all(rows[k]['status']==s for k,s in old_status.items() if s in PASS)
    return dict(sections=sections,attempts=dict(attempts),before=dict(Counter(old_status.values())),after=dict(Counter(r['status'] for r in rows.values())),external_surface=qa1,internal_surface=qa2)

