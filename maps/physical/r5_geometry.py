"""R5-only GEOS boundary: keep valid source shapes, repair invalid visual inputs,
log every repair and retry. Never mutate R0 or snap source road node sequences.
"""
from pathlib import Path
import json, math
import numpy as np
import shapely as sh
from shapely.errors import GEOSException
from shapely.geometry import Polygon, GeometryCollection
import geopandas as gp
from . import r1_bcd as b

class GeometryAudit:
    def __init__(self,out):
        self.out=Path(out);self.out.mkdir(parents=True,exist_ok=True)
        self.events=[];self.layers={};self.stage='input';self.cell=None;self.feature=None
    def record(self,**event):
        self.events.append(dict(stage=self.stage,cell=self.cell,feature=self.feature,**event))
    def save(self):
        b.dump(self.out/'R5_GEOMETRY_AUDIT.json',dict(layers=self.layers,events=self.events,stage=self.stage,cell=self.cell,feature=self.feature,repairs=sum(e['action']=='MAKE_VALID' for e in self.events),quarantined=sum(e['action']=='QUARANTINE' for e in self.events),precision_retries=sum(e['action']=='PRECISION_RETRY' for e in self.events)))
    def failure(self,op,gs,exc):
        # Bounded evidence for reproducing one failed overlay without the full R0.
        items=[];budget=2_000_000
        for g in gs:
            if g is None:continue
            w=sh.to_wkb(g,hex=True)
            if len(w)>budget:continue
            items.append(dict(wkb_hex=w,valid=bool(g.is_valid),reason=sh.is_valid_reason(g),bounds=list(g.bounds)));budget-=len(w)
            if budget<=0 or len(items)>=32:break
        b.dump(self.out/'R5_GEOMETRY_FAILURE.json',dict(operation=op,error=str(exc),stage=self.stage,cell=self.cell,feature=self.feature,inputs=items))
        self.record(action='OVERLAY_FAILED',operation=op,error=str(exc));self.save()
    def overlay(self,op,*gs):
        fn=getattr(sh,op);args=(list(gs),) if op=='union_all' else gs
        try:
            result=fn(*args)
            if not result.is_valid:raise GEOSException('Overlay produced invalid geometry: '+sh.is_valid_reason(result))
            return result
        except GEOSException as ex:
            try:fixed=[sh.make_valid(g) if not g.is_valid else g for g in gs]
            except GEOSException:
                self.failure(op,gs,ex);raise
            for grid in (0.0,.001,.01,.05):
                try:
                    result=fn(*((fixed,) if op=='union_all' else tuple(fixed)),grid_size=grid)
                    if not result.is_valid:continue
                    self.record(action='PRECISION_RETRY',operation=op,grid_m=grid,error=str(ex));return result
                except GEOSException:continue
            self.failure(op,gs,ex);raise
    def intersection(self,a,b):return self.overlay('intersection',a,b)
    def difference(self,a,b):return self.overlay('difference',a,b)
    def union(self,gs):return self.polygon(self.overlay('union_all',*list(gs)))
    def polygon(self,g):
        if g is None or g.is_empty:return Polygon()
        if g.geom_type in ('Polygon','MultiPolygon') and g.is_valid:return g
        # Union independently valid components of an overlapping multipart polygon,
        # rather than parity-cancelling their shared area with make_valid.
        if g.geom_type in ('MultiPolygon','GeometryCollection'):
            parts=[q for x in b.parts(g) for q in b.parts(sh.make_valid(x) if not x.is_valid else x)]
        else:
            parts=b.parts(sh.make_valid(g) if not g.is_valid else g)
        if not parts:return Polygon()
        return parts[0] if len(parts)==1 else self.overlay('union_all',*parts)
    def sanitize(self,gdf,layer,kind):
        self.stage='sanitize:'+layer;self.cell=None;self.feature=None
        gdf=gdf.copy();stats=dict(input=len(gdf),valid_unchanged=0,repaired=0,quarantined=0)
        allowed={'polygon':('Polygon','MultiPolygon'),'road':('LineString',),'rail':('LineString','MultiLineString')}[kind]
        good=gdf.geometry.notna() & ~gdf.geometry.is_empty & gdf.geometry.is_valid & gdf.geom_type.isin(allowed)
        stats['valid_unchanged']=int(good.sum());keep=np.ones(len(gdf),dtype=bool);geo=gdf.geometry.to_list()
        for i in np.flatnonzero(~good.to_numpy()):
            row=gdf.iloc[i];g=geo[i];sid=str(row.get('source_id',row.get('id',gdf.index[i])));self.feature=sid
            reason='NULL_GEOMETRY' if g is None else sh.is_valid_reason(g);after=None
            try:
                if g is not None and not g.is_empty and kind=='polygon' and np.isfinite(sh.get_coordinates(g)).all():after=self.polygon(g)
                # Do not change line node count/order; source routing graph is authoritative.
                if after is not None and not after.is_empty and after.is_valid and after.geom_type in allowed and after.area>0:
                    geo[i]=after;stats['repaired']+=1;self.record(action='MAKE_VALID',layer=layer,reason=reason,before_type=g.geom_type,after_type=after.geom_type,before_area_m2=float(g.area),after_area_m2=float(after.area),bounds=list(g.bounds));continue
            except GEOSException as exc:reason+='; '+str(exc)
            keep[i]=False;stats['quarantined']+=1;self.record(action='QUARANTINE',layer=layer,reason=reason,bounds=list(g.bounds) if g is not None and not g.is_empty else None)
        # Keep row IDs/metadata and original CRS; only visual geometry of repaired polygons changes.
        gdf=gdf.set_geometry(gp.GeoSeries(geo,index=gdf.index,crs=gdf.crs));self.layers[layer]=stats;self.feature=None
        return gdf.iloc[np.flatnonzero(keep)].copy()
    def load_layer(self,path,layer,extent,kind):
        import pyogrio
        from pyproj import Transformer
        self.stage='load:'+layer
        info=pyogrio.read_info(path,layer=layer);crs=info['crs']
        if not crs:raise ValueError(f'Missing CRS: {layer}')
        bbox=Transformer.from_crs('EPSG:32649',crs,always_xy=True).transform_bounds(*extent.bounds,densify_pts=21)
        try:g=gp.read_file(path,layer=layer,bbox=bbox).to_crs(32649)
        except Exception as exc:
            # GDAL spatial filters can themselves hit invalid source polygons.
            if 'TopologyException' not in str(exc) and 'side location conflict' not in str(exc):raise
            self.record(action='BBOX_READ_FALLBACK',layer=layer,error=str(exc))
            print(f'[R5 GEOMETRY] {layer}: retrying source read without GEOS spatial filter',flush=True)
            g=gp.read_file(path,layer=layer).to_crs(32649)
            q=g.bounds;x0,y0,x1,y1=extent.bounds;g=g[(q.maxx>=x0)&(q.minx<=x1)&(q.maxy>=y0)&(q.miny<=y1)].copy()
        g=self.sanitize(g,layer,kind)
        self.stage='filter:'+layer
        try:return g[g.intersects(extent)].copy()
        except GEOSException as exc:
            self.failure('filter_intersects',[extent],exc);raise
