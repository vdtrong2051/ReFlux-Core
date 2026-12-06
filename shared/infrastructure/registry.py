"""R4 geographic device references, separate from revision-specific lane bindings.

OSM signal nodes are approach observations, never surveyed pole positions.
CCTV coordinates may be open-data observations; their height and aim remain
explicit reconstructions unless those attributes exist in the source.
"""
from collections import Counter
from copy import deepcopy
from pathlib import Path
from math import atan2, degrees, dist, isfinite
from pyproj import CRS, Geod, Transformer
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree
from .catalog import need, xml, digest, heading, lane_length, canonical, map_identity

GEOD=Geod(ellps='WGS84')

def projection(net):
    location=xml(net).find('location')
    need(location is not None,'missing network projection')
    crs=CRS.from_user_input(location.get('projParameter'))
    offset=tuple(float(v) for v in location.get('netOffset').split(','))
    need(len(offset)==2 and all(isfinite(v) for v in offset),'invalid projection offset')
    return Transformer.from_crs(4326,crs,always_xy=True),Transformer.from_crs(crs,4326,always_xy=True),offset

def true_to_grid(transform,lon,lat,bearing):
    lon2,lat2,_=GEOD.fwd(lon,lat,bearing,20)
    a=transform.transform(lon,lat);b=transform.transform(lon2,lat2)
    return degrees(atan2(b[0]-a[0],b[1]-a[1]))%360

def grid_to_true(inverse,x,y,bearing):
    from math import sin,cos,radians
    a=inverse.transform(x,y)
    b=inverse.transform(x+20*sin(radians(bearing)),y+20*cos(radians(bearing)))
    return GEOD.inv(*a,*b)[0]%360

def build_registry(features,net,network):
    tr,inv,off=projection(net);lanes=sorted((l for l in network.map.lanes if not network.map.road_index[l.road_id].internal),key=lambda l:l.lane_id)
    lines=[LineString([p[:2] for p in l.geometry.points]) for l in lanes];tree=STRtree(lines)
    bounds=(min(x.bounds[0] for x in lines),min(x.bounds[1] for x in lines),max(x.bounds[2] for x in lines),max(x.bounds[3] for x in lines))
    native=xml(net);controlled={}
    for c in native.findall('connection'):
        if c.get('tl'):
            lid=c.get('from')+'_'+c.get('fromLane')
            controlled.setdefault(c.get('tl'),set()).add(lid)
    observations=[];seen={};controller_sources={}
    for feature in features:
        p=feature.get('properties',{});tags=p.get('tags',{});geom=feature.get('geometry',{})
        kind=p.get('kind')
        if tags.get('highway')=='traffic_signals':kind='OSM_TRAFFIC_SIGNAL_NODE_NOT_POLE'
        elif tags.get('man_made')=='surveillance' or tags.get('surveillance')=='traffic':kind='CCTV_CANDIDATE'
        elif tags.get('highway')=='street_lamp':kind='STREET_LAMP_CANDIDATE'
        if kind not in ('OSM_TRAFFIC_SIGNAL_NODE_NOT_POLE','CCTV_CANDIDATE','STREET_LAMP_CANDIDATE') or geom.get('type')!='Point':continue
        ident=str(feature.get('id',p.get('id',digest(geom))))
        row={'source_id':ident,'kind':kind,'source':p.get('source','OPENSTREETMAP'),'observed_at':p.get('timestamp',p.get('observed_at')),'confidence':'OPEN_DATA_NOT_SURVEYED','position_uncertainty_m':p.get('position_uncertainty_m'),'mount_height_m':None,'relative_z_m':None,'true_azimuth_deg':p.get('true_azimuth_deg'),'status':'unmatched','candidate_lane_bindings':[],'controller_ids':[]}
        try:
            lon,lat=map(float,geom['coordinates'][:2]);need(-180<=lon<=180 and -90<=lat<=90,'invalid WGS84')
            x,y=tr.transform(lon,lat);x+=off[0];y+=off[1];point=Point(x,y)
            row.update(wgs84=[lon,lat],sumo_xy_m=[x,y])
            lon2,lat2=inv.transform(x-off[0],y-off[1]);row['numeric_roundtrip_m']=abs(GEOD.inv(lon,lat,lon2,lat2)[2])
            need(row['numeric_roundtrip_m']<=.01,'projection roundtrip')
            if ident in seen:
                row['status']='merged' if seen[ident]==[lon,lat] else 'conflict'
                row['reason']='duplicate source ID' if row['status']=='merged' else 'source ID has conflicting coordinates'
            else:
                seen[ident]=[lon,lat]
                candidates=tree.query(point,predicate='dwithin',distance=25)
                ordered=sorted((int(i) for i in candidates),key=lambda i:(point.distance(lines[i]),lanes[i].lane_id))
                row['candidate_lane_bindings']=[{'lane_id':lanes[i].lane_id,'distance_m':round(point.distance(lines[i]),6)} for i in ordered[:8]]
                if not (bounds[0]-25<=x<=bounds[2]+25 and bounds[1]-25<=y<=bounds[3]+25):row['status']='outside'
                elif kind=='OSM_TRAFFIC_SIGNAL_NODE_NOT_POLE':
                    matches=[]
                    # Match controlled approach geometry, not only junction centres.
                    # The threshold is a binding search radius, not GPS accuracy.
                    for controller,lids in controlled.items():
                        ds=[]
                        for lid in lids:
                            lane=network.map.lane_index[lid];L=lane_length(lane)
                            approach=LineString([lane.geometry.sample(max(0,L-60))[:2],lane.geometry.points[-1][:2]])
                            ds.append(point.distance(approach))
                        if ds and min(ds)<=25:matches.append((min(ds),controller))
                    matches.sort();row['controller_ids']=[k for _,k in matches]
                    if len(matches)==1:
                        controller=matches[0][1];row['status']='merged' if controller in controller_sources else 'matched';controller_sources.setdefault(controller,[]).append(ident)
                    elif len(matches)>1:row.update(status='conflict',reason='multiple native controlled approaches within search radius; no automatic controller assignment')
                elif row['candidate_lane_bindings']:
                    row['status']='matched'
                    if kind=='CCTV_CANDIDATE':
                        nearest=row['candidate_lane_bindings'][0]['distance_m'];levels=[]
                        # Inspect all nearby levels, including lanes beyond the
                        # compact eight-entry binding inventory.
                        for index in ordered:
                            if point.distance(lines[index])>nearest+2:continue
                            lane=lanes[index]
                            line=LineString([v[:2] for v in lane.geometry.points]);station=min(lane_length(lane),line.project(point))
                            levels.append(lane.geometry.sample(station)[2])
                        if levels and max(levels)-min(levels)>2.5:
                            row.update(status='conflict',reason='competing nearby road levels; source lacks a verified mount level')
        except (ValueError,TypeError,KeyError,IndexError) as exc:
            row.update(status='conflict',reason=str(exc))
        observations.append(row)
    return {'schema_version':1,'projection':{'proj_parameter':native.find('location').get('projParameter'),'net_offset_m':list(off)},'observations':observations,'controller_sources':controller_sources,'classification_counts':dict(Counter(r['status'] for r in observations)),'devices':{},'scope':'OPEN_DATA_REFERENCES_AND_INFERRED_MOUNTS_NOT_FIELD_SURVEY'}

def bind_catalog(catalog,network,registry):
    need(network.map.revision=='r4','geographic registry requires R4')
    reg=deepcopy(registry);proj=reg['projection'];crs=CRS.from_user_input(proj['proj_parameter']);tr=Transformer.from_crs(4326,crs,always_xy=True);inv=Transformer.from_crs(crs,4326,always_xy=True);off=proj['net_offset_m']
    cameras=[r for r in catalog['devices'] if r['subtype']=='CCTV_CAMERA'];unused={r['device_id']:r for r in cameras}
    # Open-data camera references take precedence; IDs retain logical hierarchy.
    # Candidate z, mount height and aim are inferred, never labeled observed.
    for obs in sorted(reg['observations'],key=lambda x:x['source_id']):
        if obs['kind']!='CCTV_CANDIDATE' or obs['status']!='matched' or not unused:continue
        near=next((x for x in obs['candidate_lane_bindings'] if lane_length(network.map.lane_index[x['lane_id']])>=15),None)
        if near is None:continue
        row=min(unused.values(),key=lambda r:(dist(r['position_xyz_m'][:2],obs['sumo_xy_m']),r['device_id']));unused.pop(row['device_id'])
        lane=network.map.lane_index[near['lane_id']];line=LineString([p[:2] for p in lane.geometry.points]);s=line.project(Point(obs['sumo_xy_m']));L=lane_length(lane);station=min(L,max(0,s));ground=lane.geometry.sample(station)
        x,y=obs['sumo_xy_m'];row['position_xyz_m']=[x,y,ground[2]+6.]
        # This anchor supplies level/height and lane association only. Observed
        # XY comes exclusively from WGS84 and is checked by validate_registry.
        row['anchor']={'lane_id':lane.lane_id,'station_m':round(station,6),'height_m':6.,'lateral_m':0.};row['provenance']='OPEN_DATA_POSITION_INFERRED_MOUNT'
        row['heading_deg']=true_to_grid(tr,*obs['wgs84'],float(obs['true_azimuth_deg'])) if obs['true_azimuth_deg'] is not None else heading(row['position_xyz_m'],lane.geometry.sample(max(0,station-20)))
        row['lane_segment_refs']=[dict(lane_id=lane.lane_id,start_m=round(max(0,station-30),6),end_m=round(min(L,max(station,1)),6))]
        row['_observation']=obs
    for row in catalog['devices']:
        x,y,z=row['position_xyz_m'];lon,lat=inv.transform(x-off[0],y-off[1]);obs=row.pop('_observation',None);rid='device:'+row['device_id'];row['registry_id']=rid
        true_bearing=float(obs['true_azimuth_deg']) if obs and obs['true_azimuth_deg'] is not None else grid_to_true(inv,x-off[0],y-off[1],row['heading_deg'])
        reg['devices'][rid]={'device_id':row['device_id'],'wgs84':obs['wgs84'] if obs else [lon,lat],'source_id':obs['source_id'] if obs else None,'source':obs['source'] if obs else 'REFLUX_RULE_PLACEMENT','observed_at':obs['observed_at'] if obs else None,'confidence':'OPEN_DATA_POSITION_INFERRED_MOUNT' if obs else 'INFERRED_RULE','position_uncertainty_m':obs['position_uncertainty_m'] if obs else None,'relative_z_m':z,'vertical_source':'RELATIVE_NETWORK_PLUS_INFERRED_MOUNT','mount_height_m':6. if obs else row['anchor']['height_m'] if row['anchor'] else None,'true_azimuth_deg':true_bearing,'heading_source':'OPEN_DATA' if obs and obs['true_azimuth_deg'] is not None else 'INFERRED_LANE_AIM','lane_binding':deepcopy(row['lane_segment_refs']),'deployment':'PLANNED_MODELED' if not obs else 'CANDIDATE_NOT_SURVEYED_MOUNT'}
        if row['subtype']=='TRAFFIC_LIGHT':
            reg['devices'][rid].update(source='NATIVE_SUMO_CONTROLLER_WITH_OPEN_DATA_APPROACH_REFERENCES',approach_source_ids=reg['controller_sources'].get(row['native_tls_id'],[]),deployment='NATIVE_SIMULATION_CONTROLLER_NOT_PHYSICAL_HEAD')
    catalog.update(schema_version=2,config_revision='gd2-b1-r4',geographic_registry=reg)
    catalog['service_links']=sorted([dict(resource_id=r['device_id'],capability=c,target=ref) for r in catalog['devices'] for c in r['capability_set'] for ref in r['lane_segment_refs']],key=canonical)
    # The runtime has no GIS dependency. It verifies this package-bound numeric
    # certificate; only the compiler performs forward/inverse CRS operations.
    cert={'schema_version':1,'engine':'pyproj_WGS84_network_CRS_and_Geod_two_point_heading','map_identity':map_identity(network),'projection':deepcopy(proj),'devices':{}}
    for row in catalog['devices']:
        rid=row['registry_id'];geo=reg['devices'][rid];lon,lat=geo['wgs84'];x,y=tr.transform(lon,lat);lon2,lat2=inv.transform(x,y);error=abs(GEOD.inv(lon,lat,lon2,lat2)[2]);azimuth=true_to_grid(tr,lon,lat,geo['true_azimuth_deg']);projected=[x+off[0],y+off[1],geo['relative_z_m']]
        need(error<=.01 and dist(projected,row['position_xyz_m'])<=.01,'compiled registry projection error')
        need(abs((azimuth-row['heading_deg']+180)%360-180)<.001,'compiled registry heading error')
        cert['devices'][rid]={'wgs84':list(geo['wgs84']),'projected_sumo_xyz_m':projected,'true_azimuth_deg':geo['true_azimuth_deg'],'grid_azimuth_deg':azimuth,'numeric_roundtrip_m':error}
    cert['sha256']=digest(cert);reg['numeric_certificate']=cert

def validate_registry(catalog,network):
    from .registry_validation import validate_registry as validate_runtime
    return validate_runtime(catalog,network)

def migration_ledger(old,new):
    """Every legacy logical entity accounted for; no physical equivalence assumed."""
    by={r['device_id']:r for r in new['devices']};rows=[]
    for oldrow in old['devices']:
        row=by.get(oldrow['device_id'])
        if row and row['subtype']==oldrow['subtype']:
            rows.append({'old_id':oldrow['device_id'],'new_id':row['device_id'],'action':'preserve' if oldrow['position_xyz_m']==row['position_xyz_m'] else 'remap','reason':'logical role retained; R4 lane and geographic binding recomputed; old location was modeled'})
        elif oldrow['subtype']=='TRAFFIC_LIGHT':
            targets=[x for x in by.values() if x['subtype']=='TRAFFIC_LIGHT' and x['native_tls_id']==oldrow['native_tls_id']]
            rows.append({'old_id':oldrow['device_id'],'new_id':targets[0]['device_id'] if targets else None,'action':'remap' if targets else 'retire','reason':'native controller match' if targets else 'R2 native controller absent from R4; no replacement invented'})
        else:rows.append({'old_id':oldrow['device_id'],'new_id':None,'action':'retire','reason':'legacy modeled role not retained in R4 configuration'})
    old_ids={r['device_id'] for r in old['devices']}
    additions=[{'new_id':r['device_id'],'subtype':r['subtype'],'reason':'validated R4 native controller' if r['subtype']=='TRAFFIC_LIGHT' else 'new R4 modeled logical role'} for r in new['devices'] if r['device_id'] not in old_ids]
    return {'old_count':len(old['devices']),'new_count':len(new['devices']),'counts':dict(Counter(r['action'] for r in rows)),'rows':rows,'additions':additions,'scope':'LOGICAL_MIGRATION_NOT_PHYSICAL_DEVICE_SURVEY'}

def compile_r4_catalog(features,folder,network,key):
    """Compile a registry-backed catalog; return data without publishing files."""
    from .catalog import inputs,compile_catalog
    folder=Path(folder)
    native,tls,probe,ways,eligible=inputs(folder,network)
    registry=build_registry(features,folder/'network.net.xml',network)
    return compile_catalog(network,key,native,tls,probe,ways,eligible,registry=registry)
