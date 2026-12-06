"""Read raw OSM tags using GDAL's OSM driver; keep historic data separate."""
import re,json,hashlib,collections
from pathlib import Path

def pbf_ways(path,bbox=None):
    from pyogrio.raw import read
    from shapely import from_wkb
    meta, _, geometries, fields = read(path,layer='lines',columns=['osm_id','name','highway','other_tags'],bbox=bbox,where='highway IS NOT NULL')
    columns=dict(zip(meta['fields'],fields))
    out={}
    for i,wkb in enumerate(geometries):
        if wkb is None:continue
        geom=from_wkb(wkb)
        if geom is None or geom.geom_type!='LineString' or geom.is_empty:continue
        t={}
        for k,v in re.findall(r'"((?:\\.|[^"\\])*)"\s*=>\s*"((?:\\.|[^"\\])*)"',str(columns['other_tags'][i] or '')):t[k]=v
        t.update(highway=columns['highway'][i])
        if columns['name'][i]:t['name']=columns['name'][i]
        wid=str(columns['osm_id'][i]);out[wid]={'id':wid,'tags':t,'geometry':[{'lon':float(x),'lat':float(y)} for x,y,*_ in geom.coords]}

    return out

def historical_audit(pbf,out,graphs_zip):
    import zipfile
    from reconcile import osm_evidence,norm
    ways=pbf_ways(pbf);maps={};keynames=('duy tan','nguyen huu tho','2 thang 9','tran thi ly','nga ba hue','hoa xuan','tuy loan')
    with zipfile.ZipFile(graphs_zip) as z:
        for m in ('m01','m02','m03','m04'):
            g=json.loads(z.read(m+'/graph.json'));matches={};n=collections.Counter();corr=collections.defaultdict(collections.Counter)
            for k,e in g['edges'].items():
                oo=osm_evidence(e,ways)
                if oo:
                    n['geometry_matched']+=1;n['any_lane_tag']+=any(any(a.startswith('lanes') for a in o['tags']) for o in oo);n['directional_count']+=any(o['count'] is not None for o in oo);n['width_tag']+=any(o['width'] is not None for o in oo)
                    for o in oo:o['source']='HISTORICAL_PBF_NOT_CURRENT_TRUTH'
                    matches[k]=oo
                for label in keynames:
                    if label in norm(e['name']):
                        corr[label]['edges']+=1;corr[label]['historic_match']+=bool(oo);corr[label]['historic_lane_tag']+=any(any(a.startswith('lanes') for a in o['tags']) for o in oo);corr[label]['historic_explicit_directional_count']+=any(o['count'] is not None for o in oo)
            (out/m/'historical_pbf_comparison.json').write_text(json.dumps(matches,ensure_ascii=False,separators=(',',':')),encoding='utf8');maps[m]={'counts':dict(n),'corridors':{a:dict(b) for a,b in corr.items()}}
    r={'status':'HISTORICAL_COMPARISON_ONLY','pbf_sha256':hashlib.sha256(Path(pbf).read_bytes()).hexdigest(),'road_ways':len(ways),'maps':maps,'used_to_fill_current_cross_sections':False};(out/'HISTORICAL_PBF_AUDIT.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf8');return r
