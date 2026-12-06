"""Recover the entire municipal catalogue and fresh OSM attribute evidence.
No commercial export without authorization; no old PBF as current truth.
"""
import csv, json, hashlib, time, urllib.parse, urllib.request, concurrent.futures
from pathlib import Path
import re
from html.parser import HTMLParser
STREET="https://danang.gov.vn/ttdt/csdl/duong-pho"
class TableParser(HTMLParser):
 def __init__(self):super().__init__(convert_charrefs=True);self.rows=[];self.row=None;self.cell=None;self.celltag=None;self.text=[]
 def handle_starttag(self,tag,attrs):
  if tag=='tr':self.row=[]
  elif tag in ('td','th') and self.row is not None:self.cell=[];self.celltag=tag
  elif tag=='br' and self.cell is not None:self.cell.append(' ')
 def handle_data(self,data):
  self.text.append(data)
  if self.cell is not None:self.cell.append(data)
 def handle_endtag(self,tag):
  if tag==self.celltag and self.cell is not None and self.row is not None:self.row.append(' '.join(''.join(self.cell).split()));self.cell=None;self.celltag=None
  elif tag=='tr' and self.row is not None:self.rows.append(self.row);self.row=None;self.cell=None;self.celltag=None

def street_parse(data,page):
 h=TableParser();h.feed(data.decode('utf-8-sig',errors='strict'));t=' '.join(' '.join(h.text).split());m=re.search(r'([\d.,]+)\s*dòng\.?\s*Trang\s*(\d+)\s*/\s*(\d+)',t,re.I)
 if not m:raise ValueError('missing catalogue pagination marker')
 total,actual,pages=int(re.sub('[.,]','',m[1])),int(m[2]),int(m[3])
 if actual!=page or not 1<=pages<=500 or not 1<=total<=100000:raise ValueError(f'pagination mismatch {actual}/{pages} expected {page}')
 rows=[];expected=(page-1)*30+1
 for r in h.rows:
  if len(r)!=11 or not r[0].isdigit():continue
  if int(r[0])!=expected+len(rows):raise ValueError('nonsequential or changed street row numbers')
  row=dict(zip(['record_no','name','start','end','length_km_raw','formation_width_m_raw','carriageway_width_m_raw','sidewalk_raw','residential_area','district_raw','naming_decision'],r))
  if not row['name']:row['record_status']='UNNAMED_SOURCE_RECORD'
  rows.append(row)
 if len(rows)!=min(30,total-(page-1)*30):raise ValueError(f'incomplete page {page}, rows={len(rows)}')
 return total,pages,rows



def get(url,path,body=None,timeout=45,validate=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    r=path.with_suffix(path.suffix+'.receipt.json');key=hashlib.sha256(url.encode()+b'\0'+(body or b'')).hexdigest()
    if path.is_file() and r.is_file():
        receipt=json.loads(r.read_text(encoding='utf8'))
        if receipt['request']==key and receipt['sha256']==hashlib.sha256(path.read_bytes()).hexdigest():
            if validate:validate(path.read_bytes())
            return receipt
    req=urllib.request.Request(url,data=body,headers={'User-Agent':'ReFlux academic road dimensions research','Accept-Encoding':'identity'})
    with urllib.request.urlopen(req,timeout=timeout) as res:
        raw=res.read(100*1024*1024+1)
    if len(raw)>100*1024*1024:raise ValueError('response too large')
    if validate:validate(raw)
    path.write_bytes(raw);receipt={'url':url,'request':key,'sha256':hashlib.sha256(raw).hexdigest(),'retrieved_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())};r.write_text(json.dumps(receipt),encoding='utf8');return receipt

def catalogue(cache,seed,old_cache=None):
    import shutil
    rows={str(r['record_no']):r for r in csv.DictReader(open(seed,encoding='utf-8-sig'))};errors=[];receipts=[];total=2476;pages=83
    if old_cache and old_cache.is_dir():
        (cache/'city').mkdir(parents=True,exist_ok=True)
        for p in old_cache.glob('page_*.html'):
            r=p.with_suffix(p.suffix+'.receipt.json')
            try:
                rec=json.loads(r.read_text(encoding='utf8'));raw=p.read_bytes();page=int(p.stem.split('_')[-1]);street_parse(raw,page)
                if hashlib.sha256(raw).hexdigest()!=rec['sha256']:continue
                url=STREET+f'?pageNo={page}&pageSize=30'
                dst=cache/'city'/p.name
                if not dst.exists():
                    shutil.copy2(p,dst);dst.with_suffix(dst.suffix+'.receipt.json').write_text(json.dumps({'url':rec.get('url',url),'request':hashlib.sha256(url.encode()+b'\0').hexdigest(),'sha256':rec['sha256'],'retrieved_utc':rec.get('retrieved_at'),'reused_mr_a':True}),encoding='utf8')
            except Exception:continue
    def fetch(page):
        p=cache/'city'/f'page_{page:03d}.html';url=STREET+f'?pageNo={page}&pageSize=30'
        rec=get(url,p,timeout=18,validate=lambda b:street_parse(b,page));t,pp,rr=street_parse(p.read_bytes(),page)
        for x in rr:x.update(source_url=rec['url'],download_sha256=rec['sha256'],retrieved_at=rec['retrieved_utc'])
        return rec,t,pp,rr
    try:
        rec,total,pages,rr=fetch(1);receipts.append(rec)
        for x in rr:rows[x['record_no']]=x
    except Exception as e:errors.append({'page':1,'error':str(e)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        jobs={pool.submit(fetch,p):p for p in range(2,pages+1)}
        for f in concurrent.futures.as_completed(jobs):
            page=jobs[f]
            try:
                rec,t,pp,rr=f.result()
                if (t,pp)!=(total,pages):raise ValueError('catalogue pagination changed; inspect')
                for x in rr:rows[x['record_no']]=x
                receipts.append(rec);print(f'CITY {page}/{pages} | {len(rows)} distinct records',flush=True)
            except Exception as e:errors.append({'page':page,'error':str(e)});print(f'CITY {page} unavailable: {e}',flush=True)
    return list(rows.values()),{'pages_downloaded_or_cached':len(receipts),'records':len(rows),'reported_total':total,'complete':len(receipts)==pages and len(rows)==total,'errors':errors,'receipts':receipts}

def osm(cache,scope):
    # Four bounded queries, each captures current way versions and ordered geometry.
    # Same lineage as Overture/OSM, not an independent survey.
    ways={};errors=[];receipts=[]
    for m,s in scope.items():
        w,south,e,n=s['query_wsen'];bbox=f'{south},{w},{n},{e}'
        q=f'[out:json][timeout:120];way[highway]({bbox});out meta geom;'
        body=urllib.parse.urlencode({'data':q}).encode()
        def validate(raw):
            d=json.loads(raw)
            if d.get('remark') or not d.get('elements'):raise ValueError('incomplete/empty Overpass response')
        for url in ['https://overpass-api.de/api/interpreter','https://overpass.private.coffee/api/interpreter']:
            try:
                p=cache/'osm'/f'{m}.json';r=get(url,p,body,timeout=150,validate=validate);d=json.loads(p.read_bytes());receipts.append(r)
                for x in d['elements']:
                    if x.get('type')=='way' and x.get('geometry'):
                        if x['id'] not in ways or x.get('version',0)>ways[x['id']].get('version',0):ways[x['id']]=x
                print(f'OSM {m}: {len(d["elements"])} ways',flush=True);break
            except Exception as ex:errors.append({'map':m,'url':url,'error':str(ex)})
    return ways,{'ways':len(ways),'map_receipts':receipts,'errors':errors}

def recover_cached_osm(cache,scope):
    """Reuse the previously acquired snapshot only after validating its receipt and hashes."""
    from osm_pbf import pbf_ways
    d=cache/'geofabrik';p=d/'vietnam-latest.osm.pbf';r=p.with_suffix('.receipt.json')
    if not p.is_file() or not r.is_file():raise ValueError('no verified Geofabrik cache')
    receipt=json.loads(r.read_text(encoding='utf8'))
    if receipt.get('url')!='https://download.geofabrik.de/asia/vietnam-latest.osm.pbf':raise ValueError('unexpected source URL')
    a=hashlib.md5();b=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):a.update(block);b.update(block)
    if a.hexdigest()!=receipt.get('md5') or b.hexdigest()!=receipt.get('sha256'):raise ValueError('cached PBF checksum mismatch')
    boxes=[x['query_wsen'] for x in scope.values()];bbox=(min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes))
    print('Reusing verified Geofabrik snapshot; reading full four-map extent',flush=True)
    ways=pbf_ways(p,bbox=bbox)
    if not ways:raise ValueError('empty cached PBF road inventory')
    return ways,{'status':'REUSED_VERIFIED_PREVIOUS_ACQUISITION_SAME_LINEAGE','receipt':receipt,'bbox':bbox,'ways':len(ways)}

def cached_overpass(cache,scope):
    ways={};receipts=[];errors=[]
    for m,s in scope.items():
        p=cache/'osm'/f'{m}.json';r=p.with_suffix(p.suffix+'.receipt.json')
        try:
            raw=p.read_bytes();rec=json.loads(r.read_text(encoding='utf8'));w,south,e,n=s['query_wsen'];q=f'[out:json][timeout:120];way[highway]({south},{w},{n},{e});out meta geom;';body=urllib.parse.urlencode({'data':q}).encode()
            if rec['request']!=hashlib.sha256(rec['url'].encode()+b'\0'+body).hexdigest() or rec['sha256']!=hashlib.sha256(raw).hexdigest():raise ValueError('cached query/hash mismatch')
            d=json.loads(raw)
            if d.get('remark') or not d.get('elements'):raise ValueError('incomplete response')
            for x in d['elements']:
                if x.get('type')=='way' and x.get('geometry'):
                    k=str(x['id'])
                    if k not in ways or x.get('version',0)>ways[k].get('version',0):ways[k]=x
            receipts.append(dict(rec,map=m))
        except Exception as ex:errors.append({'map':m,'error':str(ex)})
    return ways,{'ways':len(ways),'map_receipts':receipts,'errors':errors,'status':'CACHE_ONLY'}

def geofabrik_fallback(cache,scope):
    """Fresh country extract only when Overpass coverage is incomplete. Verified MD5.
    Does not use historic reference or R2 simulation lanes.
    """
    from osm_pbf import pbf_ways
    url='https://download.geofabrik.de/asia/vietnam-latest.osm.pbf';d=cache/'geofabrik';d.mkdir(parents=True,exist_ok=True);p=d/'vietnam-latest.osm.pbf';md=d/'vietnam-latest.osm.pbf.md5';r=p.with_suffix('.receipt.json')
    def hashes(file):
        a=hashlib.md5();b=hashlib.sha256()
        with file.open('rb') as f:
            for block in iter(lambda:f.read(1024*1024),b''):a.update(block);b.update(block)
        return a.hexdigest(),b.hexdigest()
    # Retrieve the latest checksum rather than assume a previously cached PBF is current.
    with urllib.request.urlopen(urllib.request.Request(url+'.md5',headers={'User-Agent':'ReFlux academic road dimensions research'}),timeout=20) as res:md.write_bytes(res.read(4096))
    expected=md.read_text(encoding='ascii').split()[0].lower()
    if not re.fullmatch('[0-9a-f]{32}',expected):raise ValueError('invalid Geofabrik MD5')
    if not p.exists() or hashes(p)[0]!=expected:
        pending=p.with_suffix('.pending');total=0
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'ReFlux academic road dimensions research'}),timeout=60) as res,pending.open('wb') as f:
                modified=res.headers.get('Last-Modified')
                for block in iter(lambda:res.read(1024*1024),b''):
                    f.write(block);total+=len(block)
                    if total//(64*1024**2)!=(total-len(block))//(64*1024**2):print('Fresh PBF:',total//1024**2,'MiB',flush=True)
            a,b=hashes(pending)
            if a!=expected:raise ValueError('Geofabrik PBF checksum differs')
            pending.replace(p);r.write_text(json.dumps({'url':url,'md5':a,'sha256':b,'last_modified':modified,'retrieved_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}),encoding='utf8')
        finally:
            if pending.exists():pending.unlink()
    a,b=hashes(p);boxes=[x['query_wsen'] for x in scope.values()];bbox=(min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes));ways=pbf_ways(p,bbox=bbox)
    return ways,{'status':'ACQUIRED_FRESH_OSM_SAME_LINEAGE','url':url,'md5':a,'sha256':b,'bbox':bbox,'ways':len(ways),'receipt':json.loads(r.read_text(encoding='utf8')) if r.exists() else None}
