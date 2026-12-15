"""Geometry-only adoption of an explicitly pinned, admitted native artifact.

Do not regenerate traffic semantics to repair a lane offset or sampled arc.
"""
import copy
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
import numpy as np
from shapely.geometry import LineString,Point
from maps.execution.artifacts import read,save,sha,digest,files,verify
from maps.road_model.native_adapter import repair_native_offsets,forward_ring_connector,_shape,PORT_EPS
from . import native as n,structure_candidate as sc,structure_profile as sp,pipeline as p


def write_network(path,root):
    ET.ElementTree(root).write(path,encoding='utf-8',xml_declaration=True)
    # Street names/provenance can be non-ASCII. Validate serialized XML before
    # publishing any receipt rather than trusting an encoding alias.
    ET.parse(path)


def repair_rings(net,report):
    """Change only source-station folds; retain movement chains and ports."""
    connections={(c.get('from'),c.get('fromLane'),c.get('to'),c.get('toLane')):c for c in net['connections']}
    changed=[];proposals={}
    for row in report['connections']:
        if row['kind']!='ring_arc':continue
        key=tuple(row[k] for k in ('from','fromLane','to','toLane'));c=connections[key];via=c.get('via');parts=[];seen=set()
        while via:
            if via in seen or via not in net['lanes']:raise ValueError('broken admitted via chain')
            seen.add(via);lane=net['lanes'][via];points=_shape(lane);parts.append((via,points))
            eid,index=net['lane_edge'][via];link=net['internal_connections'].get((eid,index,key[2],key[3]))
            if link is None:raise ValueError('incomplete admitted via chain')
            via=link.get('via')
        if not parts:continue
        points=np.concatenate([x for _,x in parts]);axis=report['rings'][row['ring']]['axis_xy'];ref=LineString(axis)
        ss=[ref.project(Point(x[:2])) for x in points];ds=[(b-a+ref.length/2)%ref.length-ref.length/2 for a,b in zip(ss,ss[1:])]
        if min(ds,default=0.)>=-PORT_EPS:continue
        width=max(row['from_width_m'],row['to_width_m']);q=forward_ring_connector(points,axis,width)
        stations=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q[:,:2],axis=0),axis=1))]
        lengths=[np.linalg.norm(np.diff(x[:,:2],axis=0),axis=1).sum() for _,x in parts]
        if min(lengths)<=0:raise ValueError('collapsed admitted via section')
        breaks=np.r_[0,np.cumsum(lengths)];breaks=breaks/breaks[-1]*stations[-1]
        for (lid,_),lo,hi in zip(parts,breaks,breaks[1:]):
            keep=np.r_[lo,stations[(stations>lo)&(stations<hi)],hi]
            candidate=np.column_stack([np.interp(keep,stations,q[:,i]) for i in range(3)])
            value=' '.join(','.join(format(float(v),'.6f') for v in x) for x in candidate)
            if lid in proposals and proposals[lid]!=value:raise ValueError('ambiguous shared via repair')
            proposals[lid]=value
        changed.append({'movement':list(key),'min_station_step_before_m':min(ds),'hausdorff_m':LineString(q[:,:2]).hausdorff_distance(LineString(points[:,:2]))})
    for lid,value in proposals.items():net['lanes'][lid].set('shape',value)
    for junction in net['root'].findall('junction'):
        lid=junction.get('id')
        if junction.get('type')=='internal' and lid in proposals:
            for name,value in zip(('x','y','z'),_shape(net['lanes'][lid])[0]):junction.set(name,format(float(value),'.6f'))
    return changed


def build(workspace,setup,home,execution,map_key,pin_path,canonical,plan):
    from maps.execution.driver import manifest
    from maps.execution.identity import implementation
    pin=read(pin_path);old,oldm=manifest(setup,pin)
    if oldm['map_key']!=map_key or oldm['identity']['canonical_sha256']!=sha(canonical):raise ValueError('native adoption source/map mismatch')
    if pin.get('mode')=='verified_native':
        tools={name:sha(p.binary(home,name)) for name in ('sumo','netconvert')}
        if oldm['identity']['tools']!=tools:raise ValueError('verified native tools differ')
        return old,oldm
    if pin.get('mode')=='junction_height':
        from .junction_height import publish
        return publish(workspace,setup,home,execution,pin,old,oldm)
    base,basem=manifest(setup,{'revision':oldm['identity']['source_native'],'manifest_sha256':oldm['identity']['source_manifest_sha256']})
    tools={name:sha(p.binary(home,name)) for name in ('sumo','netconvert')}
    if tools!=oldm['identity']['tools']:raise ValueError('native adoption tools differ')
    inputs={'pin':pin,'base_manifest':sha(base/'manifest.json'),'canonical':sha(canonical),'implementation':implementation(workspace,'native_adoption'),'tools':tools,'mode':'shape_only_preserve_admitted_semantics'}
    revision='native-'+map_key+'-local-'+digest(inputs)[:20];out=setup/'Data/Compiled'/revision
    def build_all(tmp):
        def source(folder):
            shutil.copyfile(base/'source/source_ledger.json',folder/'source_ledger.json');save(folder/'plan.json',plan);save(folder/'adoption.json',inputs)
            return {'admitted_revision':old.name,'manifest_sha256':pin['manifest_sha256']}
        execution.store.run_at(tmp/'source','native_adoption_source',inputs,source)
        def compile_geometry(folder):
            net=n.read_net(old/'compile/network.net.xml');original=copy.deepcopy(net['root'])
            plain={e.get('id'):e for e in ET.parse(base/'compile/corrected.edg.xml').getroot().findall('edge')}
            imported=n.read_net(base/'compile/import.net.xml');nodes={j.get('id'):[float(j.get(k,'0')) for k in ('x','y','z')] for j in imported['root'].findall('junction')}
            def axis(eid):
                edge=plain[eid];shape=_shape(edge)
                return shape if len(shape) else [nodes[edge.get('from')],nodes[edge.get('to')]]
            offsets=repair_native_offsets(net,axis);solver=read(base/'compile/ring_connection_solver.json');rings=repair_rings(net,solver)
            import itertools
            for a,b in itertools.zip_longest(original.iter(),net['root'].iter()):
                if a is None or b is None or a.tag!=b.tag or len(a)!=len(b) or (a.text or '').strip()!=(b.text or '').strip():raise ValueError('admitted XML inventory changed')
                allowed={'shape'} if a.tag=='lane' else {'x','y','z'} if a.tag=='junction' and a.get('type')=='internal' else set()
                if {k:v for k,v in a.attrib.items() if k not in allowed}!={k:v for k,v in b.attrib.items() if k not in allowed}:raise ValueError('admitted non-geometry XML changed')
            sem=sc.semantic_regression(n.read_net(original),net)
            if not sem['unchanged']:raise ValueError('admitted traffic semantics changed')
            write_network(folder/'network.net.xml',net['root'])
            shutil.copyfile(base/'compile/ring_connection_solver.json',folder/'ring_connection_solver.json')
            save(folder/'grade_clearance.json',read(old/'compile/grade_clearance.json'))
            detail={'localized_offsets':offsets,'ring_station_repairs':rings,'semantics':sem,'logical_lengths_preserved':True,'all_non_geometry_attributes_unchanged':True}
            save(folder/'solved_native_geometry.json',detail);return detail
        comp,cr=execution.store.run_at(tmp/'compile','native_compilation',inputs,compile_geometry)
        network=sha(comp/'network.net.xml')
        def export(folder):
            net=n.read_net(comp/'network.net.xml');geo=read(old/'geometry/native_geometry.json')
            for lane in geo['lanes']:
                actual=net['lanes'][lane['id']];lane['shape_xyz_m']=n.shape(actual.get('shape'));lane['length_m']=float(actual.get('length'))
            junctions={x.get('id'):x for x in net['root'].findall('junction')}
            for j in geo['junctions']:
                actual=junctions[j['id']] if j['type']=='internal' else None
                if actual is not None:j['xyz_m']=[float(actual.get(k,'0')) for k in ('x','y','z')]
            geo['network_sha256']=network;save(folder/'native_geometry.json',geo)
            for name in ('route_policy.json','source_mapping.json'):
                data=read(old/'geometry'/name);data['network_sha256']=network;save(folder/name,data)
            return {'lanes':len(geo['lanes'])}
        geometry,gr=execution.store.run_at(tmp/'geometry','native_geometry',{'network':network,'adoption':digest(inputs)},export)
        def smoke(folder):
            for name in ('probe.rou.xml','route_inventory.json'):shutil.copyfile(old/'smoke'/name,folder/name)
            config=ET.Element('configuration');inp=ET.SubElement(config,'input');ET.SubElement(inp,'net-file',value='../compile/network.net.xml');ET.SubElement(inp,'route-files',value='probe.rou.xml');ET.ElementTree(config).write(folder/'probe.sumocfg',encoding='utf-8',xml_declaration=True)
            p.run_native([p.binary(home,'sumo'),'-c',folder/'probe.sumocfg','--seed','101','--step-length','0.5','--end','1800','--no-step-log','true','--fcd-output',folder/'fcd.xml','--fcd-output.attributes','id,x,y,z,angle,type,speed,lane,pos','--precision','6','--tripinfo-output',folder/'tripinfo.xml','--tripinfo-output.write-unfinished','true','--summary-output',folder/'summary.xml'],folder,folder/'sumo.log',360)
            return n.verify_smoke(folder/'tripinfo.xml',folder/'summary.xml',read(folder/'route_inventory.json'))
        execution.store.run_at(tmp/'smoke','native_smoke',{'network':network,'tools':tools,'adoption':digest(inputs)},smoke)
        inventory=files(tmp)
        man={'schema_version':1,'revision':revision,'map_key':map_key,'identity':{'kind':'geometry-only native adoption','tools':tools,'canonical_sha256':sha(canonical),'source_native':base.name,'adopted_revision':old.name,'adoption':inputs},'network_sha256':network,'geometry_sha256':sha(geometry/'native_geometry.json'),'files':inventory}
        save(tmp/'manifest.json',man);return {'revision':revision,'offsets':len(cr['detail']['localized_offsets'])}
    folder,receipt=execution.store.run('native_adoption',inputs,build_all);execution.store.bind(folder,out)
    man=read(out/'manifest.json');index=setup/'Data/Manifests'/(revision+'.json')
    if index.exists():
        if sha(index)!=sha(out/'manifest.json'):raise ValueError('immutable adoption index differs')
    else:save(index,man)
    execution.record('native_adoption',out,receipt)
    return out,man
