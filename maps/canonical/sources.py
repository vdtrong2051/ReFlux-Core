"""Source acquisition and extraction: one nationwide scan, full way references."""
from __future__ import annotations
import datetime as dt, hashlib, os, re, shutil, time, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path
from .model import require, sha, load, save, intersects, is_road
from .geo import validate_terrain

BASE='https://download.geofabrik.de/asia/vietnam-latest.osm.pbf'
LICENSE='https://www.openstreetmap.org/copyright'
HISTORIC_MD5='74da5d086de91291bedaf8d78eab7d39'

class BlockedData(RuntimeError): pass

def md5(p):
    with Path(p).open('rb') as f: return hashlib.file_digest(f,'md5').hexdigest()

def inventory(setup):
    results=[]; excluded={'Environment','node_modules','.git','__pycache__'}
    for root,dirs,files in os.walk(setup):
        dirs[:]=[d for d in dirs if d not in excluded]
        for name in files:
            p=Path(root)/name; n=name.lower()
            if n.endswith(('.osm.pbf','.pbf','.osm','.osm.gz','.geojson','.gpkg','.tif','.tiff','.d1pack','.shp')):
                if p.is_symlink(): continue
                results.append({'path':str(p),'size':p.stat().st_size,'kind':'PBF' if n.endswith('.pbf') else 'GIS_OR_OSM_CANDIDATE'})
    return sorted(results,key=lambda x:x['path'])

def fetch_md5(url):
    with urllib.request.urlopen(url+'.md5',timeout=45) as r: body=r.read(4096).decode('ascii')
    m=re.match(r'^([0-9a-fA-F]{32})\s',body); require(m,'invalid Geofabrik checksum response'); return m.group(1).lower()

def pbf_header(path):
    import osmium
    reader=osmium.io.Reader(str(path))
    try:
        h=reader.header(); stamp=h.get('osmosis_replication_timestamp'); seq=h.get('osmosis_replication_sequence_number'); generator=h.get('generator')
        return {'snapshot':str(stamp) if stamp else None,'replication_sequence':str(seq) if seq else None,'generator':str(generator) if generator else None}
    finally: reader.close()

def download(url,target,expected):
    target=Path(target); part=target.with_suffix(target.suffix+'.part'); target.parent.mkdir(parents=True,exist_ok=True)
    if part.exists() and md5(part)==expected: part.replace(target); return
    offset=part.stat().st_size if part.exists() else 0
    req=urllib.request.Request(url,headers={'User-Agent':'ReFlux-S1 canonical source recovery','Range':f'bytes={offset}-'} if offset else {'User-Agent':'ReFlux-S1 canonical source recovery'})
    if shutil.disk_usage(target.parent).free<1024**3: raise BlockedData('Less than 1 GiB free for source download')
    print('[DOWNLOAD]',url,'resume bytes',offset,flush=True)
    with urllib.request.urlopen(req,timeout=60) as r:
        resume=offset and r.status==206
        if resume: require(r.headers.get('Content-Range','').startswith(f'bytes {offset}-'),'unexpected Content-Range')
        if not resume: offset=0
        size=offset; last=time.monotonic(); start=last
        with part.open('ab' if resume else 'wb') as f:
            while chunk:=r.read(1024*1024):
                f.write(chunk); size+=len(chunk)
                if time.monotonic()-last>=5:
                    print('[DOWNLOAD]',size,'bytes',flush=True); last=time.monotonic()
                if time.monotonic()-start>1800: raise TimeoutError('Download budget exceeded; partial retained')
    if md5(part)!=expected:
        bad=part.with_name(part.name+'.checksum-failed'); part.replace(bad)
        raise BlockedData(f'Provider checksum mismatch; retained {bad}; retry with consistent snapshot')
    part.replace(target)

def acquire(setup,rows,offline=False,source=None,source_md5=None,source_url=None):
    dest=Path(setup)/'Data/Sources/OSM'; dest.mkdir(parents=True,exist_ok=True)
    receipts=[]
    for p in dest.glob('*/receipt.json'):
        try:
            r=load(p); f=p.parent/'vietnam.osm.pbf'
            if f.is_file() and sha(f)==r['sha256'] and md5(f)==r['md5'] and r['snapshot'] and r['license']=='ODbL 1.0': receipts.append((f,r))
        except (OSError,ValueError,KeyError): pass
    if source:
        if not source_md5 or not re.fullmatch('[0-9a-fA-F]{32}',source_md5) or not source_url or not source_url.startswith('https://'):
            raise BlockedData('Explicit PBF requires -SourceMd5 from publisher and -SourceUrl')
        expected=source_md5.lower(); url=source_url; p=Path(source).resolve(); require(p.is_file(),'explicit PBF missing'); require(md5(p)==expected,'explicit PBF checksum mismatch'); trust='USER_SUPPLIED_PUBLISHER_MD5'
    else:
        expected=None; url=BASE; trust='GEOFABRIK_MD5'
        if not offline:
            try: expected=fetch_md5(BASE)
            except (OSError,ValueError) as e: print('[SOURCE] checksum lookup unavailable:',e,flush=True)
        if expected:
            p=next((f for f,r in receipts if r['md5']==expected),None)
            if p is None:
                for row in rows:
                    f=Path(row['path'])
                    if row['kind']=='PBF' and md5(f)==expected: p=f; break
            if p is None:
                p=dest/expected/'vietnam.osm.pbf'
                if not p.exists(): download(BASE,p,expected)
            require(md5(p)==expected,'PBF does not match provider checksum')
        elif receipts:
            p,r=max(receipts,key=lambda pair:pair[1]['snapshot']); return p,r
        else:
            # Exact old checksum confirmed in the G0 compiler. It is historical, not latest.
            p=None
            for row in rows:
                f=Path(row['path'])
                if row['kind']=='PBF' and row['size']>100_000_000 and md5(f)==HISTORIC_MD5: p=f; break
            if p is None: raise BlockedData('No verified PBF in cache and no current provider checksum; rerun online or supply publisher checksum')
            expected=HISTORIC_MD5; url='https://download.geofabrik.de/asia/vietnam.html'; trust='G0_HISTORIC_MD5'
    header=pbf_header(p)
    if not header['snapshot']: raise BlockedData('PBF lacks replication timestamp; do not infer snapshot from filename')
    if trust=='G0_HISTORIC_MD5' and not header['snapshot'].startswith('2026-12-06T21:21:20'): raise BlockedData('Historic snapshot metadata mismatch')
    content_hash=sha(p); folder=dest/content_hash; folder.mkdir(exist_ok=True); final=folder/'vietnam.osm.pbf'
    if final.exists(): require(sha(final)==content_hash,'immutable source collision')
    elif p.resolve()!=final.resolve():
        if p.parent==dest/expected and p.name=='vietnam.osm.pbf': p.replace(final)
        else:
            temp=final.with_suffix('.pbf.tmp'); shutil.copyfile(p,temp); require(sha(temp)==content_hash,'copy checksum mismatch'); temp.replace(final)
    r={'schema_version':1,'url':url,'checksum_url':BASE+'.md5' if trust=='GEOFABRIK_MD5' else None,'verification':trust,'license':'ODbL 1.0','license_url':LICENSE,'attribution':'© OpenStreetMap contributors','sha256':content_hash,'md5':expected,'size':final.stat().st_size,**header}
    old=folder/'receipt.json'
    if old.exists():
        existing=load(old); require(existing['sha256']==content_hash,'source receipt collision'); return final,existing
    save(old,r); return final,r

def scene_feature(t):
    return any(k in t for k in ('building','building:part','waterway','landuse','natural','leisure','man_made')) or t.get('highway') in ('traffic_signals','crossing')

def extract(path,regions):
    """Libosmium scan: all candidate roads and scene ways intersecting ROI, no clip.
    Source tags stay intact; relation references outside ROI remain explicit.
    """
    import osmium
    raw={k:{'nodes':{},'ways':[],'relations':[],'missing_locations':[]} for k in regions}; way_ids={k:set() for k in regions}; tagged={k:{} for k in regions}; outside_tags={}; total=0; start=time.monotonic()
    class Scan(osmium.SimpleHandler):
        def node(self,n):
            if not n.location.valid() or not len(n.tags): return
            x,y=n.location.lon,n.location.lat; t={a.k:a.v for a in n.tags}; ident=str(n.id)
            if any(k in t for k in ('highway','barrier','access','vehicle','motor_vehicle','motorcar','motorcycle','bus','hgv','ele','junction','layer')): outside_tags[ident]=t
            for k,r in regions.items():
                b=r['bbox']
                if b[0]<=x<=b[2] and b[1]<=y<=b[3]:
                    tagged[k][ident]=t
                    if scene_feature(t) or t.get('man_made')=='surveillance' or 'surveillance' in t:
                        raw[k]['nodes'][ident]={'lon':x,'lat':y,'tags':t}
        def way(self,w):
            nonlocal total
            total+=1
            if total%250000==0: print('[SCAN]',total,'ways',round(time.monotonic()-start,1),'seconds',flush=True)
            t={a.k:a.v for a in w.tags}
            if not (is_road(t) or scene_feature(t)): return
            pts=[]; missing=[]
            for n in w.nodes:
                if n.location.valid(): pts.append((str(n.ref),n.lon,n.lat))
                else: missing.append(str(n.ref))
            if not pts: return
            x0=min(x for _,x,y in pts); y0=min(y for _,x,y in pts); x1=max(x for _,x,y in pts); y1=max(y for _,x,y in pts)
            for k,r in regions.items():
                b=r['bbox']
                if x1<b[0] or x0>b[2] or y1<b[1] or y0>b[3]: continue
                if not intersects([(x,y) for _,x,y in pts],b): continue
                ident=str(w.id)
                if missing:
                    raw[k]['missing_locations'].append({'way':ident,'missing':missing,'road':is_road(t)}); continue
                way_ids[k].add(ident); raw[k]['ways'].append({'id':ident,'nodes':[i for i,x,y in pts],'tags':t})
                for i,x,y in pts: raw[k]['nodes'][i]={'lon':x,'lat':y,'tags':tagged[k].get(i,outside_tags.get(i,{}))}
        def relation(self,r):
            t={a.k:a.v for a in r.tags}
            if not (t.get('type','').startswith('restriction') or t.get('type')=='multipolygon'): return
            members=[{'type':m.type,'ref':str(m.ref),'role':m.role} for m in r.members]
            for k in regions:
                if any(m['type']=='w' and m['ref'] in way_ids[k] for m in members): raw[k]['relations'].append({'id':str(r.id),'tags':t,'members':members})
    Scan().apply_file(str(path),locations=True,idx='flex_mem')
    for k,r in raw.items():
        r['ways'].sort(key=lambda w:int(w['id'])); r['relations'].sort(key=lambda w:int(w['id']))
        print('[EXTRACT]',k,len(r['ways']),'ways',len(r['nodes']),'nodes',flush=True)
    return raw

def terrain(setup,regions,offline,rows=(),historical=None):
    """Recover public Copernicus DSM COG tiles; local SHA and HTTP receipt, not surveyed height."""
    import math
    keys=set()
    for r in regions.values():
        x,y,u,v=r['bbox']
        keys.update((lat,lon) for lat in range(math.floor(y),math.floor(v)+1) for lon in range(math.floor(x),math.floor(u)+1))
    historical=historical or {}; result=[]; base=Path(setup)/'Data/Sources/Terrain/Copernicus-GLO30'; base.mkdir(parents=True,exist_ok=True)
    for lat,lon in sorted(keys):
        name=f'Copernicus_DSM_COG_10_{"N" if lat>=0 else "S"}{abs(lat):02}_00_{"E" if lon>=0 else "W"}{abs(lon):03}_00_DEM'
        url=f'https://copernicus-dem-30m.s3.amazonaws.com/{name}/{name}.tif'; p=base/(name+'.tif'); receipt=base/(name+'.json')
        if p.exists() and receipt.exists():
            r=load(receipt); require(sha(p)==r['sha256'] and r['url']==url,'terrain checksum mismatch'); require(validate_terrain(p,r['coverage_lon_lat'])==r['raster'],'terrain metadata changed'); result.append(r); continue
        candidates=[Path(row['path']) for row in rows if Path(row['path']).name==name+'.tif']
        known=historical.get(name+'.tif',[])
        found=next((x for x in candidates if sha(x) in known),None)
        if found is not None:
            h=sha(found); raster=validate_terrain(found,[lon,lat,lon+1,lat+1]);
            if p.exists(): require(sha(p)==h,'existing terrain conflicts with recovered G0 tile')
            else:
                tmp=p.with_suffix('.tif.part'); shutil.copyfile(found,tmp); require(sha(tmp)==h,'terrain copy mismatch'); tmp.replace(p)
            r={'name':name,'url':url,'sha256':h,'size':p.stat().st_size,'last_modified':None,'etag':None,'license_url':'https://registry.opendata.aws/copernicus-dem/','attribution':'Copernicus DEM GLO-30 (DSM), European Union / ESA / Airbus, via AWS Open Data','coverage_lon_lat':[lon,lat,lon+1,lat+1],'validation':'G0_GIS_MANIFEST_SHA256_AND_RASTER_DECODE','raster':raster};save(receipt,r);result.append(r);continue
        if offline: raise BlockedData('Verified terrain tile unavailable offline: '+name)
        tmp=p.with_suffix('.tif.part'); print('[TERRAIN]',name,flush=True)
        # Try an already recovered tile only if provider supplies a matching single-part MD5.
        candidates=[Path(row['path']) for row in rows if Path(row['path']).name==name+'.tif']
        recovered=False
        if candidates:
            try:
                with urllib.request.urlopen(urllib.request.Request(url,method='HEAD'),timeout=45) as h:
                    etag=h.headers.get('ETag'); stamp=h.headers.get('Last-Modified'); length=h.headers.get('Content-Length')
                if etag and re.fullmatch(r'"[0-9a-f]{32}"',etag):
                    for candidate in candidates:
                        if md5(candidate)==etag.strip('"'):
                            shutil.copyfile(candidate,tmp); size=tmp.stat().st_size; recovered=True; print('[REUSE TERRAIN]',candidate,flush=True); break
            except OSError: pass
        if not recovered:
            with urllib.request.urlopen(url,timeout=60) as response, tmp.open('wb') as f:
                size=0; start=time.monotonic()
                while chunk:=response.read(1024*1024):
                    f.write(chunk); size+=len(chunk)
                    if time.monotonic()-start>300: raise TimeoutError('terrain download timeout')
                length=response.headers.get('Content-Length'); stamp=response.headers.get('Last-Modified'); etag=response.headers.get('ETag')
        require(length is None or size==int(length),'terrain truncated')
        with tmp.open('rb') as f: require(f.read(4) in (b'II*\x00',b'MM\x00*',b'II+\x00',b'MM\x00+'),'not a TIFF')
        # The provider does not advertise SHA256 here; check single-part MD5 if available.
        if etag and re.fullmatch(r'"[0-9a-f]{32}"',etag): require(md5(tmp)==etag.strip('"'),'terrain ETag mismatch')
        require(size>1024,'terrain too small'); r={'name':name,'url':url,'sha256':sha(tmp),'size':size,'last_modified':stamp,'etag':etag,'license_url':'https://registry.opendata.aws/copernicus-dem/','attribution':'Copernicus DEM GLO-30 (DSM), European Union / ESA / Airbus, via AWS Open Data','coverage_lon_lat':[lon,lat,lon+1,lat+1],'validation':'RASTER_DECODE_CRS_COVERAGE_HTTP_LENGTH_LOCAL_SHA256','raster':validate_terrain(tmp,[lon,lat,lon+1,lat+1])}
        if p.exists(): require(sha(p)==r['sha256'],'existing unverified terrain differs; preserve and review'); tmp.unlink()
        else: tmp.replace(p)
        save(receipt,r); result.append(r)
    return result
