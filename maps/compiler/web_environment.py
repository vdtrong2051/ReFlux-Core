"""Fresh PBF environment extraction. Separate from accepted traffic graph."""
import argparse,json,math
from pathlib import Path
from .common import REGIONS,verify_pbf
from shapely.geometry import mapping,box,Point
from shapely import wkb
def extract(pbf,out):
    import osmium
    source=verify_pbf(pbf);out=Path(out)
    bounds={k:box(*v['bbox']) for k,v in REGIONS.items()}
    results={k:[] for k in bounds};factory=osmium.geom.WKBFactory()
    def add(geom,t,id,kind):
        if geom.is_empty:return
        for k,b in bounds.items():
            if not b.intersects(geom):continue
            g=geom.intersection(b)
            if g.is_empty or g.geom_type not in ('Polygon','MultiPolygon','Point','MultiPoint'):continue
            raw=t.get('height','').replace(' m','')
            try:h=float(raw)
            except ValueError:
                try:h=float(t.get('building:levels','2'))*3.2
                except ValueError:h=6.4
            if not math.isfinite(h):h=6.4
            results[k].append(dict(type='Feature',geometry=mapping(g),properties=dict(id=str(id),layer=kind,height=max(2.5,min(120,h)) if kind=='buildings' else 0,modeled_height=not bool(raw),name=t.get('name',''),building=t.get('building',''))))
    class Handler(osmium.SimpleHandler):
        def node(self,n):
            if n.tags.get('natural')=='tree' and n.location.valid():
                add(Point(n.location.lon,n.location.lat),{t.k:t.v for t in n.tags},n.id,'vegetation')
        def area(self,a):
            t={t.k:t.v for t in a.tags};kind=None
            if t.get('building') not in (None,'no'):kind='buildings'
            elif t.get('natural')=='water' or t.get('waterway')=='riverbank' or t.get('water'):kind='water'
            elif t.get('landuse') in ('forest','grass','meadow','recreation_ground') or t.get('leisure')=='park' or t.get('natural') in ('wood','scrub'):kind='green'
            if kind:
                try:g=wkb.loads(factory.create_multipolygon(a),hex=True)
                except (RuntimeError,ValueError):return
                if not g.is_valid:g=g.buffer(0)
                add(g,t,a.id,kind)
    Handler().apply_file(str(pbf),locations=True,idx='flex_mem')
    for k,rows in results.items():
        d=out/k;d.mkdir(parents=True,exist_ok=True)
        (d/'environment.geojson').write_text(json.dumps(dict(type='FeatureCollection',features=rows,source=source),ensure_ascii=False,separators=(',',':')),encoding='utf-8')
        print(k,'environment',len(rows),flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument('--pbf',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();extract(a.pbf,a.out)
if __name__=='__main__':main()
