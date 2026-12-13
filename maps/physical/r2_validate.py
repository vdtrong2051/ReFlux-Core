"""R2 candidate lane axes and independent geometric checks on serialized data."""
import argparse, json, collections
from pathlib import Path
import numpy as np
import geopandas as gp
import shapely as sh
from shapely.geometry import LineString, Point, Polygon
from . import r1_bcd as b, r1_ef as e
from .r2 import poly,union,local_mesh

def validate(physical):
    p=Path(physical);f=p/'physical_district.gpkg';r=e.read(p/'R2_ACCEPTANCE.json');m=e.read(p/'physical_scene_manifest.json');origin=np.asarray(m['origin_utm49n']);g=lambda n:gp.read_file(f,layer=n)
    src=g('source_roads').set_index('road_id');surfaces=g('road_surface_candidates').set_index('road_id');sections=g('r2_cross_sections');junctions=g('junction_candidates');ground=g('ground_render_union').geometry.iloc[0];rows=[];min_widths=[];gaps=[];interior_widths=[]
    for rid,ss in sections.groupby('road_id'):
        road=src.loc[rid];n=int(road.lanes)
        if n<=0:continue
        ss=ss.sort_values('station_m');shape=surfaces.loc[rid].geometry
        for x in ss.itertuples():
            if 3<x.station_m<road.geometry.length-3:interior_widths.append((x.left_m+x.right_m)/n)
        for k in range(n):
            pts=[];runs=[];prev=None;width=[]
            for x in ss.itertuples():
                if prev is not None and x.station_m-prev>8:
                    if len(pts)>1:runs.append((pts,width))
                    pts=[];width=[]
                a,c=np.array(x.geometry.coords)[[0,-1]];pts.append(a+(c-a)*(k+.5)/n);width.append((x.left_m+x.right_m)/n);prev=x.station_m
            if len(pts)>1:runs.append((pts,width))
            # No direction assignment for untagged bidirectional distributions.
            direction='UNKNOWN_DISTRIBUTION'
            if road.oneway:direction='REVERSE' if road.reverse else 'FORWARD'
            elif isinstance(road.forward_lanes,(int,float,np.number)) and np.isfinite(road.forward_lanes) and np.isfinite(road.backward_lanes) and road.forward_lanes+road.backward_lanes+road.both_ways_lanes==n:
                direction='FORWARD' if k<road.forward_lanes else 'REVERSE' if k>=n-road.backward_lanes else 'BOTH_WAYS'
            for pts,w in runs:
                geom=LineString(pts).intersection(shape)
                for part in b.parts(geom,'LineString'):
                    if part.length<.5:continue
                    min_widths.append(min(w));rows.append(dict(road_id=rid,lane_index=k,direction=direction,source='R2_MODEL_AXIS_NOT_ROUTING',minimum_sample_width_m=float(min(w)),geometry=part))
    if rows:b.frame(rows).to_file(f,layer='r2_lane_axes_candidates',driver='GPKG',index=False,mode='w')
    top=e.read(p/'source_topology.json');xy={str(x['id']):x['xy_m'] for x in top['nodes']}
    district=b.metric_bounds(m['bbox_wgs84']);ground_buffer=ground.buffer(.02);sh.prepare(ground_buffer);boundary_clipped=0
    for x in junctions.itertuples():
        pt=Point(xy[str(x.node_id)]);ids=json.loads(x.road_ids);missing=[]
        for rid in ids:
            if rid not in src.index:missing.append(rid);continue
            full=src.loc[rid].geometry.intersection(pt.buffer(2.0));near=full.intersection(district);boundary_clipped+=int(full.difference(district).length>.02);gap=0. if ground_buffer.covers(near) else near.difference(ground_buffer).length
            if gap>.05:missing.append(rid)
        if missing:gaps.append(dict(node_id=str(x.node_id),road_ids=missing))
    # Check serialized GLB marking triangles against the final road envelope.
    shapes=[Polygon(t[:,:2]) for name,ts in local_mesh(p/'physical_candidate.glb',origin) if name in ('ground_road','HUE_RING','HUE_UPPER','HUE_APPROACH_CANDIDATE') for t in ts];tree=sh.STRtree(shapes);outside=0.;bad=0;total=0
    for name,ts in local_mesh(p/'physical_candidate.glb',origin):
        if name!='lane_marking':continue
        for t in ts:
            a=Polygon(t[:,:2]);ids=tree.query(a,predicate='intersects');v=a.difference(union(a.intersection(shapes[int(i)]) for i in ids)).area;outside+=v;bad+=int(v>.01);total+=1
    result=dict(lane_axis_parts=len(rows),minimum_sample_lane_width_m=float(min(min_widths)) if min_widths else None,lane_axis_parts_below_2_5m=sum(x['minimum_sample_width_m']<2.5 for x in rows),interior_lane_width_samples=len(interior_widths),interior_lane_width_p10_p50_p90_m=np.percentile(interior_widths,[10,50,90]).tolist() if interior_widths else [],lane_direction_counts=dict(collections.Counter(x['direction'] for x in rows)),junction_checks=len(junctions),junction_axis_gap_nodes=len(gaps),boundary_clipped_approaches=boundary_clipped,junction_gaps=gaps,marking_triangles=total,marking_projected_outside_m2=outside,marking_triangles_outside_over_0_01m2=bad,scope='Candidate horizontal checks, not lane routing or surveyed width. Source heights retained.')
    r['serialized_qa']=result;r['gates']['junction_axis_continuity']='PASS_MODEL_LOCAL' if len(junctions) and not gaps else 'REVIEW_REQUIRED';r['gates']['serialized_marking_projection']='PASS_MODEL' if total and not bad else 'REVIEW_REQUIRED';e.write(p/'R2_ACCEPTANCE.json',r)
    receipt=e.read(p/'R1_BCD_ACCEPTANCE.json');receipt['gates'].update({'r2_'+k:v for k,v in r['gates'].items()});receipt['artifacts'][f.name]={'sha256':e.digest(f),'bytes':f.stat().st_size};e.write(p/'R1_BCD_ACCEPTANCE.json',receipt);e.write(p/'R2_SERIALIZED_QA.json',result);print(json.dumps(result,ensure_ascii=False),flush=True);return result
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--physical',required=True);validate(a.parse_args().physical)
