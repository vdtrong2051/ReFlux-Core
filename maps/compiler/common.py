from pathlib import Path
import hashlib,json,struct,os,subprocess,sys,unicodedata
ROOT=Path(__file__).resolve().parents[2]
REGIONS=json.loads((ROOT/'maps/regions.json').read_text(encoding='utf-8'))
REV='rebuild-a'
EXPECTED_MD5='74da5d086de91291bedaf8d78eab7d39'
def need(ok,msg):
    if not ok: raise ValueError(msg)
def sha(p,algorithm='sha256'):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,algorithm).hexdigest()
def write(p,obj):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    t=p.with_suffix(p.suffix+'.tmp');t.write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf-8');t.replace(p)
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def norm(v):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD',str(v).lower().replace('đ','d')) if unicodedata.category(c)!='Mn').split())
def match(tags,name):
    n=norm(name)
    return any(n in norm(tags.get(k,'')) for k in ('name','name:vi','alt_name','official_name','ref'))
def run(cmd,log,timeout=900):
    cmd=[str(x) for x in cmd];print('[RUN]',*cmd,flush=True)
    with Path(log).open('w',encoding='utf-8') as f:
        p=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
    if p.returncode!=0:
        tail=Path(log).read_text(encoding='utf-8',errors='replace')[-10000:]
        raise RuntimeError(f'command exit {p.returncode}; see {log}\n'+tail)
def sumo_home():
    p=Path(os.environ.get('SUMO_HOME',''))
    suffix='.exe' if os.name=='nt' else ''
    need((p/'bin'/('netconvert'+suffix)).is_file() and (p/'bin'/('sumo'+suffix)).is_file(),'Set SUMO_HOME to SUMO installation')
    sys.path.insert(0,str(p/'tools'))
    return p
def binary(home,name):return home/'bin'/(name+('.exe' if os.name=='nt' else ''))
def data_root():
    need(os.environ.get('REFLUX_MAP_ROOT'),'REFLUX_MAP_ROOT must point to compiled maps')
    return Path(os.environ['REFLUX_MAP_ROOT']).resolve()
# protobuf varint reader only for bounded PBF header/framing; actual OSM parsing is libosmium.
def fields(b):
    i=0
    def var():
        nonlocal i
        n=0
        for s in range(0,70,7):
            need(i<len(b),'truncated protobuf varint');v=b[i];i+=1;n|=(v&127)<<s
            if v<128:return n
        raise ValueError('oversize protobuf varint')
    while i<len(b):
        k=var();wire=k&7
        if wire==0:v=var()
        elif wire==2:
            n=var();need(i+n<=len(b),'truncated protobuf field');v=b[i:i+n];i+=n
        else:raise ValueError('unexpected PBF header wire type')
        yield k>>3,v
def verify_pbf(p):
    import zlib,datetime
    p=Path(p);need(p.is_file(),'PBF missing')
    md5=sha(p,'md5');need(md5==EXPECTED_MD5,'Fresh PBF MD5 mismatch: '+md5+'; use original full Windows file')
    blocks=0;header=None
    with p.open('rb') as f:
        while True:
            b=f.read(4)
            if not b:break
            need(len(b)==4,'truncated PBF size');n=struct.unpack('>I',b)[0];need(0<n<=65536,'PBF header length')
            h=f.read(n);need(len(h)==n,'truncated blob header');d=dict(fields(h));size=d[3];need(0<size<=32*1024*1024,'PBF blob length')
            blob=f.read(size);need(len(blob)==size,'truncated PBF blob')
            if blocks==0:
                need(d[1]==b'OSMHeader','missing OSMHeader')
                bb=dict(fields(blob));raw=bb.get(1) or zlib.decompress(bb[3]);header=dict(fields(raw))
            blocks+=1
    need(header is not None and blocks>1,'empty PBF')
    ts=header.get(32);seq=header.get(33)
    need(seq==4992 and isinstance(ts,int),'unexpected replication metadata')
    stamp=datetime.datetime.fromtimestamp(ts,datetime.timezone.utc).isoformat()
    need(stamp.startswith('2026-12-06T21:21:20'),'unexpected replication timestamp '+stamp)
    return dict(file=p.name,size=p.stat().st_size,md5=md5,sha256=sha(p),replication=seq,timestamp=stamp,blocks=blocks,source='Geofabrik / OpenStreetMap contributors (ODbL)')
