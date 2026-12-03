"""Build two real L1 packages from bounded OSM data; no third-party runtime dependencies.
No invented topology. Data not verified by native gates is never published as a package.
"""
import argparse, collections, datetime, hashlib, heapq, json, math, os, re, shutil, subprocess, sys, time, unicodedata, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path
MAPS={
'm02':dict(map_id='dn-hoaxuan-construction',label='M02 · Hòa Xuân',bbox=(16.0065,108.193,16.049,108.244),required=['le thanh nghi','cach mang thang tam','thang long','nguyen phuoc lan','nguyen van thong'],bridge=['cau hoa xuan','hoa xuan'],alternate=['cau nguyen tri phuong','nguyen tri phuong'],anchors=['nui thanh','2 thang 9','do xu','xo viet nghe tinh','xuan thuy','nguyen huu tho','tran huan','tran dang ninh','nguyen tri phuong'],event=dict(kind='construction',effective='2026-10-31T09:00:00+07:00',source='https://cttdt.danangportal.gov.vn/en/web/dng/w/phan-luong-giao-thong-phuc-vu-thi-cong-cum-nut-giao-thong-le-thanh-nghi-cach-mang-thang-tam-thang-long-duong-dan-len-cau-hoa-xuan',note='Historical construction plan; vehicle-class/direction/time restrictions need full source and C2 binding. Snapshot is not pre-construction as-built.')),
'm03':dict(map_id='dn-hanriver-event',label='M03 · Sông Hàn',bbox=(16.055,108.207,16.086,108.244),required=['bach dang','tran hung dao','le duan','tran phu','ngo quyen','pham van dong'],bridge=['cau song han','song han','han river bridge'],alternate=['cau rong','dragon bridge'],anchors=['3 thang 2','le loi','nguyen chi thanh','an don','nguyen cong tru','le van duyet','ho han thuong','van don','vu van dung','nguyen the loc','vo van kiet','nguyen van linh'],event=dict(kind='event',notice='8432/TB-SXD',issued='2026-05-21',dates=['2026-05-30','2026-06-06','2026-06-13','2026-06-20','2026-06-27','2026-07-11'],source='https://thuvienphapluat.vn/phap-luat/ho-tro-phap-luat/lich-cam-duong-da-nang-ngay-3052026-phuc-vu-le-hoi-phao-hoa-quoc-te-diff-2026-chi-tiet-ra-sao-271688.html',note='16h restrictions on cars with exceptions; 17h source wording conflict, not encoded. Historical event not current closure. C2 binds actual targets.'))}
ENDPOINTS=('https://overpass-api.de/api/interpreter','https://overpass.private.coffee/api/interpreter','https://maps.vk.com/osm/tools/overpass/api/interpreter')
MAJOR={'motorway','trunk','primary','secondary','tertiary','motorway_link','trunk_link','primary_link','secondary_link','tertiary_link'}
DRIVABLE=MAJOR|{'residential','unclassified','living_street','service'}
MAX_BYTES=8*1024*1024

def req(v,msg):
    if not v:raise ValueError(msg)
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,obj):Path(p).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def norm(s):
    s=''.join(c for c in unicodedata.normalize('NFD',s.lower().replace('đ','d')) if not unicodedata.combining(c));s=' '.join(re.sub(r'[^a-z0-9]+',' ',s).split());s=s.removeprefix('duong ');return {'cach mang thang 8':'cach mang thang tam','2 9':'2 thang 9','3 2':'3 thang 2'}.get(s,s)
def tags(e):return {x.get('k'):x.get('v') for x in e.findall('tag')}
def refs(e):return [x.get('ref') for x in e.findall('nd')]
def source_id(s):return s.lstrip('-').split('#',1)[0]
def xml(p,root):
    b=Path(p).read_bytes();req(b'<!DOCTYPE' not in b.upper() and b'<!ENTITY' not in b.upper(),'unsafe XML');r=ET.fromstring(b);req(r.tag==root,'unexpected XML root');return r
def dump(p,r):ET.ElementTree(r).write(p,encoding='utf-8',xml_declaration=True)
def osm_index(p):
    r=xml(p,'osm');req(r.find('remark') is None,'OSM error remark');m=r.find('meta');req(m is not None,'missing source metadata')
    snap=m.get('osm_base')
    if snap:
        parsed=datetime.datetime.fromisoformat(snap.replace('Z','+00:00'));req(parsed.tzinfo is not None,'snapshot lacks timezone')
    else:
        req(m.get('snapshot_status')=='not_provided' and re.fullmatch(r'[0-9a-f]{64}',m.get('source_file_sha256','')) is not None,'missing snapshot provenance')
    d={k:{} for k in ('node','way','relation')}
    for e in r:
        if e.tag in d:
            k=e.get('id');req(k and k not in d[e.tag],'duplicate ID');d[e.tag][k]=e
    for k,w in d['way'].items():req(len(refs(w))>=2 and all(x in d['node'] for x in refs(w)),'missing OSM node '+k)
    for k,e in d['relation'].items():req(all(x.get('ref') in d.get(x.get('type'),{}) for x in e.findall('member')),'missing relation member '+k)
    for e in d['node'].values():req(-90<=float(e.get('lat'))<=90 and -180<=float(e.get('lon'))<=180,'invalid coordinate')
    return r,d,snap
def normalize_offline(src,dest,spec):
    """Local XML export -> bounded, reference-complete road data; preserve source IDs/tags.
    Do not synthesize a snapshot date. Ignore unrelated non-road relations only.
    """
    import gzip
    src=Path(src);req(src.is_file() and not src.is_symlink(),'offline extract missing or symlink')
    req(src.name.lower().endswith(('.osm','.osm.gz')),'use OSM XML (.osm or .osm.gz), not PBF')
    cap=128*1024*1024
    req(src.stat().st_size<=cap,'offline compressed file exceeds 128 MiB')
    original_sha=sha(src);op=gzip.open if src.name.lower().endswith('.gz') else open
    with op(src,'rb') as f:b=f.read(cap+1)
    req(len(b)<=cap,'offline XML exceeds 128 MiB; request smaller extracts')
    req(b'<!DOCTYPE' not in b.upper() and b'<!ENTITY' not in b.upper(),'unsafe XML')
    r=ET.fromstring(b);req(r.tag=='osm' and r.get('version')=='0.6' and r.find('remark') is None,'invalid OSM XML export')
    snapshot=None;source_meta=r.find('meta')
    for field in ((source_meta.get('osm_base') if source_meta is not None else None),r.get('timestamp')):
        if field:
            dt=datetime.datetime.fromisoformat(field.replace('Z','+00:00'));req(dt.tzinfo is not None,'snapshot lacks timezone');snapshot=dt.astimezone(datetime.timezone.utc).isoformat();break
    s,w,n,e=spec['bbox'];bounds=r.find('bounds');source_bounds=None
    if bounds is not None:
        source_bounds=[float(bounds.get(k)) for k in ('minlat','minlon','maxlat','maxlon')]
        req(all(math.isfinite(v) for v in source_bounds),'invalid source bounds')
        sb,wb,nb,eb=source_bounds;req(sb<=s and wb<=w and nb>=n and eb>=e,'offline export bounds do not cover '+spec['map_id'])
    d={k:{} for k in ('node','way','relation')}
    for el in r:
        if el.tag in d:
            k=el.get('id');req(k and k not in d[el.tag],'duplicate source ID');d[el.tag][k]=el
    inside=set()
    for k,node in d['node'].items():
        lat,lon=float(node.get('lat')),float(node.get('lon'));req(-90<=lat<=90 and -180<=lon<=180,'invalid source coordinate')
        if s<=lat<=n and w<=lon<=e:inside.add(k)
    req(inside,'no nodes inside requested bbox '+spec['map_id'])
    ways={k for k,way in d['way'].items() if tags(way).get('highway') and inside.intersection(refs(way))}
    req(ways,'no road ways inside requested bbox '+spec['map_id'])
    base_ways=set(ways);relations={};nodes=set()
    for k,rel in d['relation'].items():
        typ=tags(rel).get('type','')
        if not (typ=='restriction' or typ.startswith('restriction:')):continue
        members=rel.findall('member')
        if not any(m.get('type')=='way' and m.get('ref') in base_ways for m in members):continue
        for m in members:
            kind,ref=m.get('type'),m.get('ref')
            req(kind in ('node','way') and ref in d[kind],f'incomplete touched restriction {k}: {kind}/{ref}; request buffered extract')
            (ways if kind=='way' else nodes).add(ref)
        relations[k]=rel
    for k in ways:
        rr=refs(d['way'][k]);req(len(rr)>=2 and all(x in d['node'] for x in rr),'missing source nodes for selected way '+k+'; request buffered extract');nodes.update(rr)
    out=ET.Element('osm',version='0.6',generator='ReFlux GD1B2 offline normalization')
    meta={'source_file_sha256':original_sha,'snapshot_status':'provided' if snapshot else 'not_provided'}
    if snapshot:meta['osm_base']=snapshot
    ET.SubElement(out,'meta',**meta)
    for kind,ids in (('node',nodes),('way',ways),('relation',relations)):
        for k in sorted(ids):
            el=d[kind][k]
            # No mapper account names/UIDs in distributed map packages.
            for name in ('user','uid','changeset'):el.attrib.pop(name,None)
            out.append(el)
    dump(dest,out);osm_index(dest)
    req(sha(src)==original_sha,'source file changed while reading')
    return dict(snapshot=snapshot,snapshot_status=meta['snapshot_status'],source_file=src.name,source_file_sha256=original_sha,source_file_bytes=src.stat().st_size,source_bounds=source_bounds,raw_counts={k:len(v) for k,v in d.items()},normalized_counts={'node':len(nodes),'way':len(ways),'relation':len(relations)},transformation='bounded highway ways and complete touched restrictions; mapper user/uid/changeset omitted; no generated geometry',provider_hint=(source_meta.get('source_url') if source_meta is not None else None) or 'local OSM extract; provider not declared',upstream_file_sha256=(source_meta.get('source_file_sha256') if source_meta is not None else None),coverage_status='bounds_contains_request' if source_bounds else 'bounds_not_provided; required anchors and connectivity still gated')

def acquire(spec,cache,offline=None):
    cache.mkdir(parents=True,exist_ok=True);p=cache/'raw.osm';m=cache/'source.json'
    if p.exists() and m.exists():
        info=read(m);req(info['sha256']==sha(p) and info['bbox']==list(spec['bbox']),'cache mismatch');osm_index(p)
        if offline: req(info.get('source_file_sha256')==sha(offline),'offline source differs from cached source; use separate kit/cache')
        return p,info
    req(not p.exists() and not m.exists(),'partial cache, preserve for review')
    req(offline,'R3 requires local OSM XML extract; supply -M02Osm and -M03Osm (same file allowed). Overpass disabled.')
    tmp=cache/'raw.part';errors=[]
    try:
        info=normalize_offline(offline,tmp,spec)
        info.update(url='offline extract: '+Path(offline).name,retrieved_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),effective_date=info['snapshot'],sha256=sha(tmp),bbox=list(spec['bbox']),license='ODbL 1.0',attribution='© OpenStreetMap contributors',license_url='https://www.openstreetmap.org/copyright',endpoint_errors=[])
        tmp.replace(p);write(m,info);return p,info
    except Exception as exc:
        tmp.unlink(missing_ok=True);write(cache/'errors.json',[{'source':Path(offline).name,'error':str(exc)}]);raise

def subset(raw,spec,dest,source):
    r,d,snap=osm_index(raw);ways=d['way'];nodes=d['node'];ll={k:(float(e.get('lon')),float(e.get('lat'))) for k,e in nodes.items()};s,w,n,e=spec['bbox'];anchors=set(spec['required']+spec['anchors']+spec['bridge']+spec['alternate']);T={k:tags(v) for k,v in ways.items()};names={k:norm(t.get('name','')) for k,t in T.items()}
    def within(k):return any(w<=ll[x][0]<=e and s<=ll[x][1]<=n for x in refs(ways[k]))
    # Whole source ways, major roads and named local roads. No service/private alleys by default.
    selected={k for k,t in T.items() if within(k) and t.get('highway') in DRIVABLE and (t.get('highway') in MAJOR or names[k] in anchors or t.get('junction')=='roundabout' or t.get('bridge') not in (None,'no')) and t.get('access') not in ('private','no') and t.get('motor_vehicle') not in ('private','no')}
    nodeways=collections.defaultdict(set)
    for k,t in T.items():
        if t.get('highway') in DRIVABLE and t.get('access') not in ('private','no') and t.get('motor_vehicle') not in ('private','no'):
            for x in refs(ways[k]):nodeways[x].add(k)
    # Include one-hop named local connectors and complete touched roundabouts; no fabricated edges.
    for _ in range(2):
        touched={x for k in selected for x in refs(ways[k])};selected|={k for x in touched for k in nodeways[x] if within(k) and (T[k].get('junction')=='roundabout' or T[k].get('highway')=='unclassified' or names[k] in anchors)}
    # Keep every restriction touching selected roads as quarantine evidence, even if the via/from/to way is omitted.
    rels={};included={}
    for k,v in d['relation'].items():
        if not (tags(v).get('type','')=='restriction' or tags(v).get('type','').startswith('restriction:')):continue
        members=[m.attrib for m in v.findall('member')];ww={m['ref'] for m in members if m['type']=='way'}
        if ww&selected:rels[k]={'id':k,'tags':tags(v),'members':members}
        if ww and ww<=selected and all(m['type'] in ('node','way') for m in members):included[k]=v
    # Largest connected component (only disconnected fragments are removed). Required anchors checked afterwards.
    rem=set(selected);components=[]
    while rem:
        first=min(rem);rem.remove(first);comp={first};q=[first]
        for k in q:
            for x in refs(ways[k]):
                for v in sorted(nodeways[x]&rem):rem.remove(v);comp.add(v);q.append(v)
        components.append(comp)
    req(components,'no selected roads');selected=max(components,key=lambda c:(len(c),sorted(c)));nn={x for k in selected for x in refs(ways[k])};included={k:v for k,v in included.items() if all(m.get('ref') in (selected if m.get('type')=='way' else nn) for m in v.findall('member'))}
    matches={name:sorted(k for k in selected if names[k]==name) for name in spec['required']+spec['anchors']};req(all(matches[x] for x in spec['required']),'required named anchor missing: '+str([x for x in spec['required'] if not matches[x]]))
    def bridge_group(aliases):return sorted(k for k in selected if T[k].get('bridge') not in (None,'no') and names[k] in aliases)
    bridges=bridge_group(spec['bridge']);alternate=bridge_group(spec['alternate']);req(bridges and alternate,'named main/alternative bridge not found; no invented topology')
    out=ET.Element('osm',version='0.6',generator='ReFlux GD1B2 source subset');out.append(r.find('meta'))
    for k in sorted(nn):out.append(nodes[k])
    for k in sorted(selected):out.append(ways[k])
    for k,v in sorted(included.items()):out.append(v)
    dump(dest,out);osm_index(dest)
    # Quarantine every touched restriction in L1. Source tags preserved; no general rerouting.
    blocked=sorted({m['ref'] for v in rels.values() for m in v['members'] if m['type']=='way'})
    return dict(source=source,source_sha256=sha(raw),candidate_sha256=sha(dest),bbox=list(spec['bbox']),anchor_ways=matches,bridge_ways=bridges,alternate_bridge_ways=alternate,counts={'nodes':len(nn),'ways':len(selected),'relations':len(included)},components=sorted([len(c) for c in components],reverse=True),restriction_relations=list(rels.values()),blocked_source_ways=blocked,retained_extent=[min(ll[x][0] for x in nn),min(ll[x][1] for x in nn),max(ll[x][0] for x in nn),max(ll[x][1] for x in nn)],missing_tags={a:sum(a not in T[k] for k in selected) for a in ('lanes','width','maxspeed','oneway')},scope='whole source ways, candidate bbox, representative only')

def points(s):return [tuple(map(float,t.split(','))) if t.count(',')==2 else (*map(float,t.split(',')),0.) for t in s.split()]
def fmt(p):return f'{p[0]:.9f},{p[1]:.9f},{p[2]:.9f}'
def slope_envelope(z,adj):
    # Least upper Lipschitz minorant via multi-source Dijkstra; average with dual majorant.
    def solve(initial):
        a=list(initial);q=[(v,i) for i,v in enumerate(a)];heapq.heapify(q)
        while q:
            v,i=heapq.heappop(q)
            if v!=a[i]:continue
            for j,c in adj[i]:
                if v+c<a[j]-1e-10:a[j]=v+c;heapq.heappush(q,(a[j],j))
        return a
    lo=solve(z);hi=solve([-v for v in z]);return [(a-b)/2 for a,b in zip(lo,hi)]
def harden(src,dest,source_osm):
    root=xml(src,'net');osm=xml(source_osm,'osm');wt={w.get('id'):tags(w) for w in osm.findall('way')};wn={w.get('id'):set(refs(w)) for w in osm.findall('way')};allp=[];ix={};adj=[];seq={};laneids={};lanes={};laneedge={};ed={e.get('id'):e for e in root.findall('edge')};repairs=[]
    def idx(p):
        if p not in ix:ix[p]=len(allp);allp.append(p);adj.append([])
        return ix[p]
    def link(i,j):
        if i!=j:
            c=.098*math.hypot(allp[i][0]-allp[j][0],allp[i][1]-allp[j][1]);adj[i].append((j,c));adj[j].append((i,c))
    for k,e in ed.items():
        for l in e.findall('lane'):
            p=points(l.get('shape'));clean=[p[0]]
            for x in p[1:]:
                if x!=clean[-1]:clean.append(x)
            if len(clean)==1:
                req(k.startswith(':') and float(l.get('length'))==.1,'degenerate normal lane '+l.get('id'));clean*=2
            if clean!=p:repairs.append({'lane':l.get('id'),'kind':'exact_duplicate_cleanup'})
            # Reject vertical-only segment, do not create artificial horizontal coordinates.
            req(all(a[:2]!=b[:2] or (len(clean)==2 and a==b and k.startswith(':') and float(l.get('length'))==.1) for a,b in zip(clean,clean[1:])),'vertical-only segment '+l.get('id'))
            if not k.startswith(':'):
                # Remove a tiny near-collinear reversal only if deviation is bounded.
                j=1
                while j<len(clean)-1:
                    a,b,c=clean[j-1:j+2];u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1]);den=math.hypot(*u)*math.hypot(*v)
                    if den and (u[0]*v[0]+u[1]*v[1])/den<-.875:
                        dx,dy=c[0]-a[0],c[1]-a[1];dd=dx*dx+dy*dy
                        t=max(0.,min(1.,((b[0]-a[0])*dx+(b[1]-a[1])*dy)/dd)) if dd else 0.
                        error=math.hypot(b[0]-a[0]-t*dx,b[1]-a[1]-t*dy)
                        if dd>0 and error<=.5:
                            repairs.append({'lane':l.get('id'),'kind':'bounded_sharp_join_cleanup','removed':b,'deviation_m':error});clean.pop(j);continue
                    j+=1
            ids=[idx(x) for x in clean];lanes[l.get('id')]=ids;laneedge[l.get('id')]=k;laneids[k,l.get('index')]=l.get('id');seq[l.get('id')]=l
            for a,b in zip(ids,ids[1:]):link(a,b)
    for c in root.findall('connection'):
        a=lanes[laneids[c.get('from'),c.get('fromLane')]];b=lanes[laneids[c.get('to'),c.get('toLane')]];v=lanes.get(c.get('via'));link(a[-1],v[0] if v else b[0])
    z0=[p[2] for p in allp];z=slope_envelope(z0,adj);req(max(abs(v) for v in z)<=50,'relative Z outside bound')
    def pnew(i):return (*allp[i][:2],z[i])
    for k,ids in lanes.items():seq[k].set('shape',' '.join(fmt(pnew(i)) for i in ids))
    # Use nearest ORIGINAL 3D lane vertex to update only Z of junction/edge sidecar shapes.
    cells=collections.defaultdict(list)
    for i,p in enumerate(allp):cells[int(p[0]//20),int(p[1]//20)].append(i)
    def project(p):
        if p in ix:return pnew(ix[p])
        x,y=int(p[0]//20),int(p[1]//20);ids=[i for dx in (-1,0,1) for dy in (-1,0,1) for i in cells[x+dx,y+dy]]
        req(ids,'no nearby lane for junction/edge shape');i=min(ids,key=lambda i:math.dist(allp[i],p));return (*p[:2],z[i])
    for e in ed.values():
        if e.get('shape'):e.set('shape',' '.join(fmt(project(p)) for p in points(e.get('shape'))))
    for j in root.findall('junction'):
        p=(float(j.get('x')),float(j.get('y')),float(j.get('z','0')));j.set('z',str(project(p)[2]))
        if j.get('shape'):j.set('shape',' '.join(fmt(project(p)) for p in points(j.get('shape'))))
    # Check crossing segments of distinct OSM layers, excluding shared source nodes and endpoint contacts.
    def layer(k):
        t=wt.get(source_id(k),{});return int(t.get('layer','1' if t.get('bridge') not in (None,'no') else '-1' if t.get('tunnel') not in (None,'no') else '0'))
    edge_connections={(c.get('from'),c.get('to')) for c in root.findall('connection')};segments=[];grid=collections.defaultdict(list);witness=[];constraints=[];cross=lambda a,b:a[0]*b[1]-a[1]*b[0]
    for lid,ids in lanes.items():
        k=laneedge[lid]
        if k.startswith(':') or source_id(k) not in wt:continue
        for ia,ib in zip(ids,ids[1:]):
            a,b=pnew(ia),pnew(ib);l=layer(k);row=(k,a,b,l,ia,ib);i=len(segments);segments.append(row)
            xs=range(int(min(a[0],b[0])//50),int(max(a[0],b[0])//50)+1);ys=range(int(min(a[1],b[1])//50),int(max(a[1],b[1])//50)+1);req(len(xs)*len(ys)<10000,'segment grid budget')
            candidates=set(j for x in xs for y in ys for j in grid[x,y])
            for j in candidates:
                q,c,d,h,ic,id_=segments[j]
                if l==h or source_id(k)==source_id(q) or wn[source_id(k)]&wn[source_id(q)]:continue
                u=(b[0]-a[0],b[1]-a[1]);v=(d[0]-c[0],d[1]-c[1]);delta=(c[0]-a[0],c[1]-a[1]);den=cross(u,v)
                if abs(den)<1e-9:continue
                t,s=cross(delta,v)/den,cross(delta,u)/den
                if not (0<t<1 and 0<s<1):continue
                za=a[2]+t*(b[2]-a[2]);zb=c[2]+s*(d[2]-c[2]);gap=(za-zb)*(1 if l>h else -1)
                sign=1 if l>h else -1;co=collections.defaultdict(float)
                for ix_,coef in ((ia,sign*(1-t)),(ib,sign*t),(ic,-sign*(1-s)),(id_,-sign*s)):co[ix_]+=coef
                co={i:v for i,v in co.items() if abs(v)>1e-12};constraints.append(co)
                witness.append({'edge_a':k,'edge_b':q,'gap_m':round(gap,4),'direct_connection':(k,q) in edge_connections or (q,k) in edge_connections})
            for x in xs:
                for y in ys:grid[x,y].append(i)
    # Project the approximate crossing inequalities and slope inequalities jointly.
    # No topology edits; bounded iteration, reject if the feasible set is not found.
    edgeslope=[(i,j,c) for i,row in enumerate(adj) for j,c in row if i<j];iterations=0
    if any(v['gap_m']<3.05 for v in witness):
        for iteration in range(400):
            iterations=iteration+1;error=0.
            for co in constraints:
                gap=sum(z[i]*v for i,v in co.items());delta=3.05-gap
                if delta>0:
                    den=sum(v*v for v in co.values());req(den>0,'infeasible crossing constraint');error=max(error,delta)
                    for i,v in co.items():z[i]+=delta*v/den
            for i,j,c in edgeslope:
                delta=z[i]-z[j];excess=abs(delta)-c
                if excess>0:
                    error=max(error,excess);change=math.copysign(excess/2,delta);z[i]-=change;z[j]+=change
            if error<.0001:break
    req(max(abs(v) for v in z)<=50,'relative Z outside bound after crossing correction')
    for w,co in zip(witness,constraints):w['gap_m']=round(sum(z[i]*v for i,v in co.items()),4)
    # Update all serialized Z after constraint refinement; original junction/edge XY still unchanged.
    for k,ids in lanes.items():seq[k].set('shape',' '.join(fmt(pnew(i)) for i in ids))
    original=xml(src,'net')
    for old,new in zip(original.findall('edge'),root.findall('edge')):
        if old.get('shape'):new.set('shape',' '.join(fmt(project(p)) for p in points(old.get('shape'))))
    for old,new in zip(original.findall('junction'),root.findall('junction')):
        p=(float(old.get('x')),float(old.get('y')),float(old.get('z','0')));new.set('z',str(project(p)[2]))
        if old.get('shape'):new.set('shape',' '.join(fmt(project(p)) for p in points(old.get('shape'))))
    grade_violations=[{'point_a':i,'point_b':j,'excess_m':abs(z[i]-z[j])-c} for i,j,c in edgeslope if abs(z[i]-z[j])>c+.0002]
    dump(dest,root);result=dict(method='relative Z Lipschitz envelope and bounded projection; no DEM',points=len(allp),iterations=iterations,max_change_m=max(abs(a-b) for a,b in zip(z,z0)),grade_limit=.10,geometry_repairs=repairs,grade_crossings=witness,grade_failures=[v for v in witness if v['gap_m']<3.0 or v['direct_connection']],slope_violations=grade_violations,relative_only=True)
    return result

def allowed(l,cls='passenger'):
    return ('allow' not in l.attrib or cls in l.get('allow','').split() or 'all' in l.get('allow','').split()) and not {cls,'all'}&set(l.get('disallow','').split())
def restriction_policy(net, relations):
    """Conservative passenger probe policy. No turn is inferred from geometry.
    no_* via-node: ban the source pair everywhere (a conservative superset).
    no_* via-way: ban every via-to pair (including terminal pair).
    only_* via-node: enforce at the explicit junction; unknown junction -> quarantine.
    A single conditional rule is enforced at all times; exemptions are not relaxed.
    Unknown/malformed forms quarantine all member ways. Not a general traffic-law engine.
    """
    junctions={j.get('id') for j in net.findall('junction')}
    incoming={(source_id(e.get('id')),e.get('to')) for e in net.findall('edge') if e.get('function','normal')=='normal' and not e.get('id','').startswith(':')}
    blocked=set();bans=set();only=[];decisions=[]
    for row in relations:
        members=row['members']; t=row['tags']; ways={x['ref'] for x in members if x['type']=='way'}
        frm=[x['ref'] for x in members if x['role']=='from' and x['type']=='way']
        to=[x['ref'] for x in members if x['role']=='to' and x['type']=='way']
        via=[x for x in members if x['role']=='via']
        rule=t.get('restriction','')
        conditional=t.get('restriction:conditional','')
        if conditional and not rule:
            match=re.fullmatch(r'(no_[a-z_]+|only_[a-z_]+)\s*@\s*\([^;]+\)',conditional)
            rule=match.group(1) if match else ''
        valid=(len(frm)==1 and len(to)==1 and bool(via) and len(members)==2+len(via)
               and t.get('type')=='restriction' and not any(k.startswith('restriction:') and k!='restriction:conditional' for k in t)
               and not (conditional and t.get('restriction')))
        mode='quarantine'
        if valid and rule in ('no_left_turn','no_right_turn','no_straight_on','no_u_turn','no_entry','no_exit'):
            if len(via)==1 and via[0]['type']=='node':
                bans.add((frm[0],to[0]));mode='ban_source_pair'
            elif all(x['type']=='way' for x in via):
                bans.update((x['ref'],to[0]) for x in via);mode='ban_all_via_to_pairs'
        elif valid and rule in ('only_left_turn','only_right_turn','only_straight_on','only_u_turn') and len(via)==1 and via[0]['type']=='node' and via[0]['ref'] in junctions and (frm[0],via[0]['ref']) in incoming:
            only.append((frm[0],via[0]['ref'],to[0]));mode='only_at_node'
        if mode=='quarantine':blocked.update(ways)
        decisions.append(dict(id=row['id'],mode=mode,rule=rule,conditional_enforced_all_times=bool(conditional and mode!='quarantine')))
    return dict(version=1,blocked_source_ways=sorted(blocked),banned_source_pairs=[list(x) for x in sorted(bans)],only_at_nodes=[list(x) for x in sorted(set(only))],decisions=decisions)

def route_graph(net, policy):
    edges={e.get('id'):e for e in net.findall('edge') if e.get('function','normal')=='normal' and not e.get('id','').startswith(':')}
    blocked=set(policy['blocked_source_ways']);bans={tuple(x) for x in policy['banned_source_pairs']}
    only=collections.defaultdict(set)
    for f,j,t in policy['only_at_nodes']:only[f,j].add(t)
    valid={k for k,e in edges.items() if source_id(k) not in blocked and any(allowed(l) for l in e.findall('lane'))}
    adj=collections.defaultdict(set);li={(k,l.get('index')):l for k,e in edges.items() for l in e.findall('lane')}
    all_lanes={l.get('id'):l for e in net.findall('edge') for l in e.findall('lane')}
    for c in net.findall('connection'):
        a,b=c.get('from'),c.get('to')
        if a not in valid or b not in valid:continue
        f,t=source_id(a),source_id(b);j=edges[a].get('to')
        if (f,t) in bans:continue
        targets=only.get((f,j))
        if targets and (len(targets)!=1 or t not in targets):continue
        if not allowed(li[a,c.get('fromLane')]) or not allowed(li[b,c.get('toLane')]):continue
        via=c.get('via')
        if via and (via not in all_lanes or not allowed(all_lanes[via])):continue
        adj[a].add(b)
    return edges,valid,adj

def check_probe_path(path,edges,valid,adj):
    req(len(path)>=2 and all(x in valid for x in path),'unsafe or quarantined probe edge')
    req(all(b in adj.get(a,set()) for a,b in zip(path,path[1:])),'forbidden or disconnected probe movement')

def probe_group(edges,valid,adj,ways,existing=()):
    """Find short explicit probes through distinct directed bridge edges.
    Search both approach and exit; do not accept a truncated bridge as a full crossing.
    """
    ways=set(ways);reverse=collections.defaultdict(set)
    for a,bs in adj.items():
        for b in bs:reverse[b].add(a)
    lengths={k:float(e.find('lane').get('length')) for k,e in edges.items()}
    def walk(start,graph):
        prev={start:None};dist={start:lengths[start]};heap=[(dist[start],start)]
        while heap:
            d,a=heapq.heappop(heap)
            if d!=dist[a]:continue
            for b in sorted(graph[a]):
                cost=d+lengths[b]
                if cost<=1800 and cost<dist.get(b,float('inf')):
                    dist[b]=cost;prev[b]=a;heapq.heappush(heap,(cost,b))
        return prev,dist
    def chain(prev,k):
        result=[]
        while k is not None:result.append(k);k=prev[k]
        return result
    found=[]
    for k in sorted(valid):
        if source_id(k) not in ways:continue
        before,bd=walk(k,reverse);after,ad=walk(k,adj)
        starts=sorted((a for a in before if source_id(a) not in ways),key=lambda x:(bd[x],x))
        ends=sorted((b for b in after if source_id(b) not in ways),key=lambda x:(ad[x],x))
        candidates=[]
        for a in starts:
            for b in ends:
                length=bd[a]+ad[b]-lengths[k]
                if length>1800:break
                if length<80:continue
                path=chain(before,a)+list(reversed(chain(after,b)))[1:]
                if len(path)>=3 and len(set(path))==len(path) and path not in existing and path not in found:
                    check_probe_path(path,edges,valid,adj)
                    candidates.append((length,tuple(path)))
            if candidates:break
        if candidates:found.append(list(min(candidates)[1]))
        if len(found)>=3:break
    return found

def build_routes(net,manifest,output):
    r=xml(net,'net');policy=restriction_policy(r,manifest['restriction_relations'])
    edges,valid,adj=route_graph(r,policy);routes=[];groups={}
    for tag,ways in [('main',manifest['bridge_ways']),('alternate',manifest['alternate_bridge_ways'])]:
        found=probe_group(edges,valid,adj,ways,routes)
        req(found,'no safe route through '+tag+' bridge');routes.extend(found);groups[tag]=found
    rou=ET.Element('routes');ET.SubElement(rou,'vType',id='car',vClass='passenger',length='4.5',minGap='2.5',maxSpeed='13.89',sigma='0',speedFactor='1',speedDev='0')
    for i,path in enumerate(routes):
        v=ET.SubElement(rou,'vehicle',id=f'b2-{i}',type='car',depart=str(i*4),departLane='best');ET.SubElement(v,'route',edges=' '.join(path))
    dump(output,rou);return dict(vehicle_count=len(routes),groups=groups,policy=policy)

def build(key,cache,folder,netconvert,offline=None):
    spec=MAPS[key];raw,source=acquire(spec,cache,offline);folder.mkdir(parents=True,exist_ok=False);osm=folder/'source.osm';m=subset(raw,spec,osm,source);write(folder/'candidate_manifest.json',m)
    rawnet=cache/'native.net.xml';args=[str(netconvert),'--osm-files',str(osm),'--output-file',str(rawnet),'--junctions.join','false','--osm.layer-elevation','5','--osm.turn-lanes','true'];write(cache/'netconvert_args.json',args)
    with (cache/'netconvert.log').open('w',encoding='utf-8') as f:subprocess.run(args,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=120)
    grade=harden(rawnet,folder/'network.net.xml',osm);write(folder/'elevation.json',grade);req(not grade['grade_failures'] and not grade['slope_violations'],'grade separation/slope constraints unresolved; inspect elevation.json')
    route=build_routes(folder/'network.net.xml',m,folder/'demand.rou.xml');write(folder/'restrictions.json',dict(blocked_source_ways=route['policy']['blocked_source_ways'],relations=m['restriction_relations'],movement_policy=route['policy'],scope='conservative source movement rules; unresolved forms quarantined; not full turn-law reconstruction',probes=route))
    write(folder/'scenario.json',dict(schema_version=1,map_id=spec['map_id'],map_revision='r1',config_file='simulation.sumocfg',step_ms=100,seed=101));(folder/'simulation.sumocfg').write_text('<configuration><input><net-file value="network.net.xml"/><route-files value="demand.rou.xml"/></input></configuration>',encoding='utf-8')
    def box(s,w,n,e):return [[w,s],[e,s],[e,n],[w,n],[w,s]]
    w,s,e,n=m['retained_extent'];write(folder/'boundary.geojson',dict(type='FeatureCollection',features=[dict(type='Feature',properties={'kind':'query_extent'},geometry={'type':'Polygon','coordinates':[box(*spec['bbox'])]}),dict(type='Feature',properties={'kind':'retained_envelope','scope':'representative; core anchors in manifest'},geometry={'type':'Polygon','coordinates':[box(s,w,n,e)]})]));write(folder/'event_metadata.json',dict(**spec['event'],status='DOCUMENTED_NOT_ACTUATED',named_anchor_ways=m['anchor_ways'],main_bridge_ways=m['bridge_ways'],alternate_bridge_ways=m['alternate_bridge_ways']))
    (folder/'LICENSE.md').write_text('# OSM database\n© OpenStreetMap contributors — ODbL 1.0\nhttps://www.openstreetmap.org/copyright\nhttps://opendatacommons.org/licenses/odbl/1-0/\nSource snapshot, retrieval and SHA256: manifest.json. Source subset and derived SUMO network distributed under ODbL. Relative elevation and probe routes are model assumptions. No claim of as-built or historical reconstruction.\n',encoding='utf-8')
    if __package__:
        from .gd1b2_render_geometry import network_ledger
    else:
        from gd1b2_render_geometry import network_ledger
    write(folder/'render_junction_repairs.json',network_ledger(folder/'network.net.xml'))
    files={p.name:sha(p) for p in folder.iterdir() if p.is_file()};write(folder/'manifest.json',dict(schema_version=1,map_id=spec['map_id'],revision='r1',key=key,label=spec['label'],quality='L1',files=files,source=source,scope='representative-fixed-routes-read-only'));(folder.parent/'.gitattributes').write_text('r1/* -text\n',encoding='ascii');return route
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--map',choices=MAPS,required=True);p.add_argument('--cache',type=Path,required=True);p.add_argument('--folder',type=Path,required=True);p.add_argument('--netconvert',type=Path,required=True);p.add_argument('--offline',type=Path);a=p.parse_args();print(build(a.map,a.cache,a.folder,a.netconvert,a.offline))
