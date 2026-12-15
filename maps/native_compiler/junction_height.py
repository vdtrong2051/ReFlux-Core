"""Local native junction elevation corrections from the existing port field."""
import numpy as np
from shapely.geometry import LineString,Point
from maps.road_model.junction_patch import JunctionPatch,geometry_clusters
from maps.road_model.network_surface import points


def split_field(path,patch):
    """Insert collinear XY knots at every field simplex boundary."""
    path=np.asarray(path,float);out=[]
    edges=[] if patch.flat else [LineString(patch.vertices[[a,b]]) for tri in patch.mesh.simplices for a,b in zip(tri,np.roll(tri,-1))]
    for a,b in zip(path,path[1:]):
        segment=LineString([a[:2],b[:2]]);fractions=[0.,1.]
        if segment.length>0:
            for edge in edges:
                hit=segment.intersection(edge)
                hits=[hit] if hit.geom_type=='Point' else list(hit.geoms) if hit.geom_type=='MultiPoint' else []
                fractions.extend(segment.project(q)/segment.length for q in hits)
        for f in sorted(set(round(float(t),12) for t in fractions))[:-1]:out.append(a+(b-a)*f)
    out.append(path[-1]);out=np.array(out);out[:,2]=patch.height(out[:,:2]);return out


def correct(geo,junction_ids):
    clusters=geometry_clusters(geo);changes={};report=[]
    for jid in junction_ids:
        c=clusters[jid];ls=list(c['lanes'].values())
        patch=JunctionPatch(list(c['ports'].values()),[(points(l),l['width_m']) for l in ls])
        if patch.max_gradient>.20+1e-7:raise ValueError('native junction gradient exceeds limit')
        ports=np.array(list(c['ports'].values()))
        if np.max(np.abs(patch.height(ports[:,:2])-ports[:,2]))>1e-6:raise ValueError('normal ports changed')
        delta=0.
        for lane in ls:
            original=points(lane);q=split_field(original,patch)
            delta=max(delta,float(np.max(np.abs(patch.height(original[:,:2])-original[:,2]))))
            changes[lane['id']]=q.tolist()
        report.append({'junction':jid,'lanes':len(ls),'maximum_gradient':patch.max_gradient,'maximum_z_correction_m':delta,'ports':ports.tolist()})
    return changes,report

def publish(workspace,setup,home,execution,pin,old,oldm):
    """Publish a new immutable native derivative, without netconvert."""
    import copy,shutil,itertools,xml.etree.ElementTree as ET
    from maps.execution.artifacts import read,save,sha,digest,files
    from maps.native_compiler import native as n,structure_candidate as sc,structure_profile as sp,pipeline as pipeline
    from maps.native_compiler.local_repair import write_network
    tools={name:sha(pipeline.binary(home,name)) for name in ('sumo','netconvert')}
    if tools!=oldm['identity']['tools']:raise ValueError('native tools differ')
    inputs={'pin':pin,'implementation':{str(p):sha(workspace/p) for p in ('maps/native_compiler/junction_height.py','maps/native_compiler/local_repair.py','maps/road_model/junction_patch.py')},'tools':tools}
    revision='native-'+oldm['map_key']+'-height-'+digest(inputs)[:20]
    def build(tmp):
        for folder in ('source','compile','geometry','smoke'):(tmp/folder).mkdir()
        for name in ('source_ledger.json','plan.json'):
            if (old/'source'/name).exists():shutil.copyfile(old/'source'/name,tmp/'source'/name)
        geo=read(old/'geometry/native_geometry.json');changes,report=correct(geo,pin['junctions'])
        net=n.read_net(old/'compile/network.net.xml');original=copy.deepcopy(net['root'])
        for lid,q in changes.items():net['lanes'][lid].set('shape',' '.join(','.join(format(v,'.9f') for v in xyz) for xyz in q))
        for j in net['root'].findall('junction'):
            if j.get('type')=='internal' and j.get('id') in changes:
                q=changes[j.get('id')][0]
                for k,v in zip(('x','y','z'),q):j.set(k,format(v,'.9f'))
                if j.get('shape'):
                    oldz=float(original.find("junction[@id='"+j.get('id')+"']").get('z','0'));delta=q[2]-oldz
                    j.set('shape',' '.join(','.join(format(v,'.9f') for v in (x,y,z+delta)) for x,y,z in n.shape(j.get('shape'))))
        sem=sc.semantic_regression(n.read_net(original),net)
        if not sem['unchanged']:raise ValueError('traffic semantics changed')
        for a,b in zip(original.iter(),net['root'].iter()):
            allowed={'shape'} if a.tag=='lane' and a.get('id') in changes else {'x','y','z','shape'} if a.tag=='junction' and a.get('type')=='internal' and a.get('id') in changes else set()
            if a.tag!=b.tag or {k:v for k,v in a.attrib.items() if k not in allowed}!={k:v for k,v in b.attrib.items() if k not in allowed}:raise ValueError('nongeometry XML changed')
        seams=sc.continuity_regression(n.read_net(original),net)
        if seams['new_seam_count']:raise ValueError('new via seams')
        for l in geo['lanes']:
            if l['id'] in changes:l['shape_xyz_m']=n.shape(net['lanes'][l['id']].get('shape'))
        junctions={j.get('id'):j for j in net['root'].findall('junction')}
        for j in geo['junctions']:
            if j['id'] in changes:
                actual=junctions[j['id']];j['xyz_m']=[float(actual.get(k,'0')) for k in ('x','y','z')]
                if actual.get('shape'):j['shape_xyz_m']=n.shape(actual.get('shape'))
        write_network(tmp/'compile/network.net.xml',net['root']);network=sha(tmp/'compile/network.net.xml');geo['network_sha256']=network
        save(tmp/'geometry/native_geometry.json',geo)
        for name in ('route_policy.json','source_mapping.json'):
            data=read(old/'geometry'/name);data['network_sha256']=network;save(tmp/'geometry'/name,data)
        clearance=read(old/'compile/grade_clearance.json');byid={l['id']:l for l in geo['lanes']};bad=[]
        for row in clearance['samples']:
            vals=[sp.height_at(byid[lid]['shape_xyz_m'],row['xy']) for lid in row['lanes']];zs=[v[1] for v in vals];gap=(zs[0]-zs[1])*(1 if row['layers'][0]>row['layers'][1] else -1);row.update(z=zs,clearance_m=gap,xy_errors_m=[v[0] for v in vals])
            if gap<sp.MIN_CLEARANCE-1e-5 or max(v[0] for v in vals)>.25:bad.append(row)
        clearance.update(violations=bad,min_clearance_m=min(r['clearance_m'] for r in clearance['samples']),recomputed_from_network_sha256=network)
        if bad:raise ValueError('new clearance violation')
        save(tmp/'compile/grade_clearance.json',clearance);save(tmp/'compile/height_correction.json',report);save(tmp/'compile/semantics.json',sem);save(tmp/'compile/continuity.json',seams)
        for name in ('ring_connection_solver.json',):shutil.copyfile(old/'compile'/name,tmp/'compile'/name)
        for name in ('probe.rou.xml','route_inventory.json'):shutil.copyfile(old/'smoke'/name,tmp/'smoke'/name)
        folder=tmp/'smoke';config=ET.Element('configuration');i=ET.SubElement(config,'input');ET.SubElement(i,'net-file',value='../compile/network.net.xml');ET.SubElement(i,'route-files',value='probe.rou.xml');ET.ElementTree(config).write(folder/'probe.sumocfg')
        pipeline.run_native([pipeline.binary(home,'sumo'),'-c',folder/'probe.sumocfg','--seed','101','--step-length','0.5','--end','1800','--no-step-log','true','--fcd-output',folder/'fcd.xml','--fcd-output.attributes','id,x,y,z,angle,type,speed,lane,pos','--precision','6','--tripinfo-output',folder/'tripinfo.xml','--tripinfo-output.write-unfinished','true','--summary-output',folder/'summary.xml'],folder,folder/'sumo.log',360)
        smoke=n.verify_smoke(folder/'tripinfo.xml',folder/'summary.xml',read(folder/'route_inventory.json'));save(folder/'verification.json',smoke)
        for name,stage,detail in (('source','native_height_source',{'admitted_revision':old.name}),('compile','native_compilation',{'height_fields':report,'semantics':sem}),('geometry','native_geometry',{'lanes':len(geo['lanes'])}),('smoke','native_smoke',smoke)):
            folder=tmp/name
            save(folder/'receipt.json',{'schema':1,'stage':stage,'inputs':inputs,'files':files(folder),'detail':detail,'status':'PASS'})
        man={'schema_version':1,'revision':revision,'map_key':oldm['map_key'],'identity':{'kind':'localized junction height correction','tools':tools,'canonical_sha256':oldm['identity']['canonical_sha256'],'adopted_revision':old.name,'input_manifest_sha256':sha(old/'manifest.json'),'correction':inputs},'network_sha256':network,'geometry_sha256':sha(tmp/'geometry/native_geometry.json'),'files':files(tmp)};save(tmp/'manifest.json',man)
        return {'revision':revision,'corrected_lanes':len(changes),'smoke':smoke}
    folder,receipt=execution.store.run('native_height',inputs,build);out=setup/'Data/Compiled'/revision;execution.store.bind(folder,out);man=read(out/'manifest.json');index=setup/'Data/Manifests'/(revision+'.json')
    if index.exists() and sha(index)!=sha(out/'manifest.json'):raise ValueError('native index changed')
    if not index.exists():save(index,man)
    execution.record('native_height',out,receipt);return out,man
