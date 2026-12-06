"""Rebuild B1/B2/D1/D2 sidecars against the native R4 candidate, externally.
No old R2 coordinate or coverage reuse. Not an activation of the R4 product.
"""
import json, math, traceback, sys
from pathlib import Path
from collections import Counter
from pyproj import CRS,Transformer,Geod
from reconstruct_candidate import read,write,sha,MAPS
from shapely.geometry import Point,LineString
from shapely.strtree import STRtree
ROOT=Path(__file__).resolve().parents[2]

def projection(net):
 import xml.etree.ElementTree as ET
 loc=ET.parse(net).getroot().find('location');proj=CRS.from_user_input(loc.get('projParameter'));offset=tuple(float(x) for x in loc.get('netOffset').split(','));return Transformer.from_crs(4326,proj,always_xy=True),Transformer.from_crs(proj,4326,always_xy=True),offset

def true_heading(transform,lon,lat,bearing):
 lon2,lat2,_=Geod(ellps='WGS84').fwd(lon,lat,bearing,20);a=transform.transform(lon,lat);b=transform.transform(lon2,lat2);return math.degrees(math.atan2(b[0]-a[0],b[1]-a[1]))%360

def observed_registry(features,net,network):
 tr,inv,off=projection(net);items=[];lines=[];ids=[]
 for l in network.map.lanes:
  if not network.map.road_index[l.road_id].internal:
   lines.append(LineString([p[:2] for p in l.geometry.points]));ids.append(l.lane_id)
 tree=STRtree(lines)
 for f in features:
  geom=f.get('geometry',{});p=f.get('properties',{});tags=p.get('tags',{});kind=None
  if tags.get('highway')=='traffic_signals':kind='OSM_TRAFFIC_SIGNAL_NODE_NOT_POLE'
  elif tags.get('man_made')=='surveillance' or tags.get('surveillance')=='traffic':kind='CCTV_CANDIDATE'
  elif tags.get('highway')=='street_lamp':kind='STREET_LAMP_CANDIDATE'
  if geom.get('type')!='Point' or not kind:continue
  try:
   lon,lat=map(float,geom['coordinates'][:2]);x,y=tr.transform(lon,lat);x+=off[0];y+=off[1];pt=Point(x,y);idx=tree.query(pt,predicate='dwithin',distance=25)
   if not len(idx):continue
   d=sorted((pt.distance(lines[int(i)]),ids[int(i)]) for i in idx);near=[{'lane_id':k,'distance_m':round(v,3)} for v,k in d[:5]];bearing=p.get('true_azimuth_deg');heading=true_heading(tr,lon,lat,float(bearing)) if bearing is not None else None
   lon2,lat2=inv.transform(x-off[0],y-off[1]);_,_,err=Geod(ellps='WGS84').inv(lon,lat,lon2,lat2)
   items.append({'type':'Feature','id':str(f.get('id',p.get('id',f'{kind}:{lon}:{lat}'))),'geometry':{'type':'Point','coordinates':[lon,lat]},'properties':{'kind':kind,'source':p.get('source','OSM_OR_EXISTING_DEVICE_FEATURES'),'confidence':'OPEN_DATA','observed_at':p.get('timestamp'),'position_uncertainty_m':None,'sumo_xy_m':[x,y],'true_azimuth_deg':bearing,'grid_azimuth_deg':heading,'candidate_lane_bindings':near,'projection_roundtrip_m':abs(err),'status':'GEOGRAPHIC_REFERENCE_NOT_SURVEYED_MOUNT'}})
  except (ValueError,TypeError,KeyError):continue
 return {'type':'FeatureCollection','features':items}

def migrate(folder,key,n,features):
 sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend')]
 from shared.infrastructure.catalog import inputs,compile_catalog,validate_catalog,map_identity,report,xml
 from scripts.gd2b2_coverage import eligible_lanes
 from shared.perception.coverage import LaneIndex,Camera,compile_coverage,coverage_report
 from shared.perception.engine import SensorEngine
 from shared.perception.station import Layout
 from shared.graphs.model import GraphTopology
 from shared.clusters.model import ClusterTopology
 from shared.visualization import scene as scene_mod
 from geometry_pipeline.mesh import build_geometry
 d=Path(folder);result={}
 plans={p.parent.name:read(p) for p in d.glob('events/*/plan.json')}
 write(d/'event_metadata.json',{'status':'R4_SYNTHETIC_VALIDATED_TARGETS','network_sha256':sha(d/'network.net.xml'),'named_anchor_ways':{},'events':{k:{'plan_sha256':sha(d/'events'/k/'plan.json'),'target_lanes':[a['lane_id'] for a in p['actions']],'scope':p.get('scope',p.get('origin'))} for k,p in plans.items()}})
 # Device observations remain physically fixed; do not invent measured CCTV mounts or treat TLS nodes as poles.
 try:
  registry=observed_registry(features,d/'network.net.xml',n);write(d/'devices_observed.geojson',registry);result['observed_registry']={'count':len(registry['features']),'max_roundtrip_m':max((f['properties']['projection_roundtrip_m'] for f in registry['features']),default=None)}
 except Exception:result['observed_registry_error']=traceback.format_exc()
 try:
  from shared.infrastructure.registry import build_registry,migration_ledger
  native,tls,probe,ways,eligible=inputs(d,n);geographic=build_registry(features,d/'network.net.xml',n);catalog=compile_catalog(n,key,native,tls,probe,ways,eligible,registry=geographic);validate_catalog(catalog,n,native,tls);write(d/'infrastructure_candidate.json',catalog);write(d/'device_registry.json',catalog['geographic_registry']);result['B1']=report(catalog,n,eligible)
  result['registry_classification']=geographic['classification_counts']
  legacy=ROOT/'config/infrastructure/gd2-b1'/(key+'.json')
  if legacy.is_file():write(d/'device_migration_ledger.json',migration_ledger(read(legacy),catalog))
  # Convert modeled infrastructure to stable geographic sidecar for subsequent revision migration.
  tr,inv,off=projection(d/'network.net.xml');geo=[]
  for r in catalog['devices']:
   x,y,z=r['position_xyz_m'];lon,lat=inv.transform(x-off[0],y-off[1]);geo.append({'type':'Feature','id':r['device_id'],'geometry':{'type':'Point','coordinates':[lon,lat]},'properties':{'kind':r['subtype'],'confidence':'INFERRED_RULE','source':'RECONSTRUCTED_R4_MODELED_CATALOG','relative_z_m':z,'true_azimuth_deg':None,'grid_azimuth_deg':r['heading_deg'],'lane_binding':r['lane_segment_refs']}})
  write(d/'devices_modeled_geographic.geojson',{'type':'FeatureCollection','features':geo})
  index=LaneIndex(n,eligible_lanes(d,n));cams=[Camera.from_row(r) for r in catalog['devices'] if r['subtype']=='CCTV_CAMERA' and r['config_enabled']];cov=compile_coverage(index,cams);identity={k:v for k,v in map_identity(n).items() if k!='network_sha256'};identity.update(config_hash=catalog['config_hash'],session_id='r4-static',run_id='r4-static');engine=SensorEngine(index=index,cameras=cams,coverage=cov,identity=identity);layout=Layout(identity,{r['device_id']:r for r in catalog['devices']},{c.device_id:c for c in cams},cov,{lid:l.geometry.stations()[-1] for lid,l in index.lanes.items()},engine.profile_hash,n,d);write(d/'coverage_candidate.json',{'identity':identity,'coverage':cov});result['B2']=coverage_report(index,cov,eligible)
  plans={p.parent.name:read(p) for p in d.glob('events/*/plan.json')};permissions={l.get('id'):{'allow':l.get('allow'),'disallow':l.get('disallow')} for e in xml(d/'network.net.xml').findall('edge') for l in e.findall('lane')};t=GraphTopology(n,layout,plans,permissions);result['D1']={'topology_hash':t.topology_hash,'lanes':len(t.lanes),'devices':len(t.devices),'links':len(t.links),'nominal_m':t.nominal_m}
  c=ClusterTopology(t);result['D2']={'cluster_hash':c.cluster_hash,'clusters':len(c.clusters),'boundaries':len(c.boundaries),'membership':len(c.membership)};write(d/'cluster_candidate.json',{'identity':identity,'membership':c.membership,'clusters':c.clusters,'boundaries':c.boundaries,'cluster_hash':c.cluster_hash})
  # Remove display-only offsets for candidate output, without mutating released scene module on disk.
  prior=scene_mod.OFFSETS;scene_mod.OFFSETS={}
  try:scene=scene_mod.build_scene(n,t,c);write(d/'gd2_scene_candidate.json',scene);result['scene']={'counts':scene['counts'],'scope':scene['scope'],'bytes':(d/'gd2_scene_candidate.json').stat().st_size}
  finally:scene_mod.OFFSETS=prior
 except Exception:result['migration_error']=traceback.format_exc()
 try:
  geom=build_geometry(n);result['renderer_geometry']={'status':'BUILT_EXISTING_PRODUCT_MESH','surfaces':len(geom['surfaces'])};write(d/'renderer_geometry_candidate.json',geom)
 except Exception:result['renderer_geometry']={'status':'FAIL','error':traceback.format_exc()}
 write(d/'MIGRATION_REPORT.json',result);return result
