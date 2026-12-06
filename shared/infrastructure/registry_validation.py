"""Dependency-free validation of compiler-certified R4 geographic bindings.

CRS/geodesic conversion is performed by the GIS compiler with pyproj. Runtime
checks the numeric certificate tied to the exact canonical map and immutable
package hashes. It does not claim to independently execute a CRS transform.
"""
from math import dist
from .catalog import need,number,digest,map_identity

def validate_registry(catalog,network):
    reg=catalog['geographic_registry'];projection=reg['projection'];entries=reg['devices'];seen=set();reference=network.map.georeference
    need(projection['proj_parameter']==reference.crs and tuple(projection['net_offset_m'])==tuple(reference.net_offset),'registry projection differs from canonical network')
    cert=reg.get('numeric_certificate')
    need(isinstance(cert,dict) and set(cert)=={'schema_version','engine','map_identity','projection','devices','sha256'},'missing/invalid registry numeric certificate')
    need(cert['schema_version']==1 and cert['engine']=='pyproj_WGS84_network_CRS_and_Geod_two_point_heading','unsupported registry numeric certificate')
    need(cert['sha256']==digest({k:v for k,v in cert.items() if k!='sha256'}),'registry certificate digest')
    need(cert['map_identity']==map_identity(network) and cert['projection']==projection,'registry certificate map identity')
    for row in catalog['devices']:
        rid=row['registry_id'];need(rid not in seen and rid in entries and rid in cert['devices'],'registry identity');seen.add(rid);geo=entries[rid];proof=cert['devices'][rid]
        need(geo['device_id']==row['device_id'] and geo['lane_binding']==row['lane_segment_refs'],'registry binding differs')
        point=geo['wgs84'];need(isinstance(point,list) and len(point)==2 and all(number(v) for v in point) and -180<=point[0]<=180 and -90<=point[1]<=90,'registry WGS84')
        need(point==proof['wgs84'],'registry position drift: geographic coordinate differs from numeric certificate')
        projected=proof['projected_sumo_xyz_m'];need(isinstance(projected,list) and len(projected)==3 and all(number(v) for v in projected),'registry projected coordinates')
        need(number(geo['relative_z_m']) and abs(geo['relative_z_m']-projected[2])<=.01 and dist(projected,row['position_xyz_m'])<=.01,'registry position drift')
        need(number(proof['numeric_roundtrip_m']) and 0<=proof['numeric_roundtrip_m']<=.01,'registry numeric roundtrip certificate')
        need(number(geo['true_azimuth_deg']) and 0<=geo['true_azimuth_deg']<360 and geo['true_azimuth_deg']==proof['true_azimuth_deg'] and number(proof['grid_azimuth_deg']),'registry heading certificate')
        need(abs((proof['grid_azimuth_deg']-row['heading_deg']+180)%360-180)<.001,'registry heading drift')
        need(geo['confidence'] in ('INFERRED_RULE','OPEN_DATA_POSITION_INFERRED_MOUNT'),'registry confidence')
        if row['provenance']=='OPEN_DATA_POSITION_INFERRED_MOUNT':
            candidates=[o for o in reg['observations'] if o['source_id']==geo['source_id'] and o['kind']=='CCTV_CANDIDATE' and o['status']=='matched']
            need(len(candidates)==1 and candidates[0]['wgs84']==point,'observed position changed')
            need(row['anchor'] is not None and row['anchor']['height_m']==geo['mount_height_m'] and row['anchor']['lane_id'] in {c['lane_id'] for c in candidates[0]['candidate_lane_bindings']},'observed mount/binding differs')
            # The lane anchor is an association, while WGS84 owns physical XY.
            # Its z/mount inference must still agree with the bound road level.
            anchor=row['anchor'];lane=network.map.lane_index[anchor['lane_id']];ground=lane.geometry.sample(min(anchor['station_m'],lane.geometry.stations()[-1]))[2]
            need(abs(row['position_xyz_m'][2]-ground-anchor['height_m'])<=.01,'observed camera level differs from lane binding')
    need(seen==set(entries)==set(cert['devices']),'unreferenced registry entry')
