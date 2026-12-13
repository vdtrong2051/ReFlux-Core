"""Canonical geographic coordinates and explicit projected model CRS."""
from __future__ import annotations
import math
from .model import require

def projection(region):
    from pyproj import Transformer
    forward=Transformer.from_crs('EPSG:4326','EPSG:32649',always_xy=True)
    inverse=Transformer.from_crs('EPSG:32649','EPSG:4326',always_xy=True)
    x,y,u,v=region['bbox']; origin=region['focus']; ox,oy=forward.transform(*origin)
    samples=[(x,y),(x,v),(u,y),(u,v),tuple(origin)]
    for lon,lat in samples:
        e,n=forward.transform(lon,lat); ll=inverse.transform(e,n)
        require(all(math.isfinite(a) for a in (e,n,*ll)) and max(abs(ll[0]-lon),abs(ll[1]-lat))<1e-6,'CRS round trip failed')
    return {'projected_crs':'EPSG:32649','local_origin_projected_m':[ox,oy],'axis_order':['east','north'],'native_offset':'DEFERRED_TO_NETCONVERT','transform':'WGS84 lon/lat -> UTM49N; subtract projected origin for local XY'}

def validate_terrain(path,coverage):
    import rasterio
    with rasterio.open(path) as ds:
        require(ds.count==1 and ds.width>=1000 and ds.height>=1000 and ds.crs is not None and ds.crs.to_epsg()==4326,'unexpected DEM raster metadata')
        # Pixel alignment varies by half a sample. Use raster resolution, not survey tolerances.
        a,b,c,d=coverage; bounds=ds.bounds; dx,dy=map(abs,ds.res)
        require(bounds.left<=a+dx and bounds.bottom<=b+dy and bounds.right>=c-dx and bounds.top>=d-dy,'DEM does not cover declared tile')
        band=ds.read(1,masked=True); require(band.count()>0,'DEM has no valid elevation samples')
        return {'crs':ds.crs.to_string(),'width':ds.width,'height':ds.height,'bounds':list(bounds),'resolution_deg':[dx,dy],'valid_pixels':int(band.count()),'vertical_reference':'EGM2008 per Copernicus DEM product specification; not ellipsoidal height'}
