"""D2 additive contract: bounded local operator-delegation policy, no physical devices."""
import hashlib
import math
import re
import json

MAP_KEYS=('map_id','map_revision','map_hash','geometry_hash')
CLASSES=frozenset(('passenger','motorcycle','truck','bus'))
MUTATIONS=frozenset(('SET_SPEED_LIMIT','RESTRICT_LANE','CLOSE_LANE','REOPEN_LANE','REQUEST_SIGNAL_PHASE','SET_SIGNAL_TIMING','ACTIVATE_FALLBACK','RESTORE_DEFAULT'))
COMMANDS=MUTATIONS|{'INSPECT_TARGET'}
LANE_COMMANDS=frozenset(('SET_SPEED_LIMIT','RESTRICT_LANE','CLOSE_LANE','REOPEN_LANE','INSPECT_TARGET','RESTORE_DEFAULT'))
SIGNAL_COMMANDS=frozenset(('REQUEST_SIGNAL_PHASE','SET_SIGNAL_TIMING','INSPECT_TARGET','RESTORE_DEFAULT'))
ROLE_COMMANDS={'IOC':COMMANDS,'EDGE_STATION':COMMANDS-{'ACTIVATE_FALLBACK'},'COMMAND_UAV':COMMANDS-{'ACTIVATE_FALLBACK','CLOSE_LANE'},'SIGNAL_UAV':SIGNAL_COMMANDS,'GUIDE_UAV':{'INSPECT_TARGET'},'SCOUT_UAV':{'INSPECT_TARGET'},'GROUND_INFRASTRUCTURE':LANE_COMMANDS|SIGNAL_COMMANDS}
PARENTS={'IOC':set(),'EDGE_STATION':{'IOC'},'COMMAND_UAV':{'EDGE_STATION'},'SIGNAL_UAV':{'COMMAND_UAV'},'GUIDE_UAV':{'COMMAND_UAV'},'SCOUT_UAV':{'COMMAND_UAV'},'GROUND_INFRASTRUCTURE':{'EDGE_STATION'}}

def check(ok,code):
    if not ok: raise ValueError(code)

def ident(x):return isinstance(x,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',x) is not None

def unique_list(x,allowed=None,limit=128):
    check(isinstance(x,list) and 0<len(x)<=limit and all(ident(v) for v in x) and len(set(x))==len(x),'INVALID_POLICY_LIST')
    check(allowed is None or set(x)<=allowed,'INVALID_POLICY_GRANT')
    return set(x)

def number(x):return type(x) in (float,int) and math.isfinite(x)

def policy_hash(p):return hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def validate_policy(p):
    check(isinstance(p,dict) and set(p)=={'schema_version','map','actors','targets','constraints'} and type(p['schema_version']) is int and p['schema_version']==1,'INVALID_POLICY')
    m=p['map'];check(isinstance(m,dict) and set(m)==set(MAP_KEYS) and all(ident(m[k]) for k in MAP_KEYS[:2]) and all(isinstance(m[k],str) and re.fullmatch('[a-f0-9]{64}',m[k]) for k in MAP_KEYS[2:]),'INVALID_POLICY_MAP')
    a,t,c=p['actors'],p['targets'],p['constraints']
    check(isinstance(a,dict) and 1<=len(a)<=64 and isinstance(t,dict) and 1<=len(t)<=128,'INVALID_POLICY_CAPACITY')
    check(isinstance(c,dict) and set(c)=={'min_speed_mps','max_speed_mps','min_green_s','max_green_s','max_lease_ms','heartbeat_timeout_ms'},'INVALID_CONSTRAINTS')
    check(all(number(c[k]) for k in ('min_speed_mps','max_speed_mps','min_green_s','max_green_s')) and 1<=c['min_speed_mps']<=c['max_speed_mps']<=13.89 and 5<=c['min_green_s']<=c['max_green_s']<=120,'INVALID_CONSTRAINTS')
    check(type(c['max_lease_ms']) is int and 1000<=c['max_lease_ms']<=30000 and type(c['heartbeat_timeout_ms']) is int and 1000<=c['heartbeat_timeout_ms']<=5000,'INVALID_CONSTRAINTS')
    zones=set()
    for target,row in t.items():
        check(ident(target) and target!='simulator' and not target.startswith(':') and isinstance(row,dict) and set(row)=={'kind','zone'} and row['kind'] in ('LANE','SIGNAL') and ident(row['zone']),'INVALID_TARGET');zones.add(row['zone'])
    roots=[]
    for name,row in a.items():
        check(ident(name) and isinstance(row,dict) and set(row)=={'kind','parent_id','zones','capabilities'} and isinstance(row['kind'],str) and row['kind'] in ROLE_COMMANDS,'INVALID_ACTOR')
        kind=row['kind'];unique_list(row['zones'],zones);unique_list(row['capabilities'],ROLE_COMMANDS[kind])
        if kind=='IOC':check(row['parent_id'] is None,'INVALID_PARENT');roots.append(name)
        else:
            parent=row['parent_id'];check(ident(parent) and parent in a and parent!=name,'INVALID_PARENT')
    check(len(roots)==1,'INVALID_IOC_ROOT')
    for name,row in a.items():
        if row['parent_id'] is not None:
            parent=a[row['parent_id']];check(parent['kind'] in PARENTS[row['kind']] and set(row['zones'])<=set(parent['zones']) and set(row['capabilities'])<=set(parent['capabilities']),'DELEGATION_EXCEEDS_PARENT')
    return p


def authorize(p,cmd):
    check(all(cmd[k]==p['map'][k] for k in MAP_KEYS),'POLICY_MAP_MISMATCH')
    actor=p['actors'].get(cmd['issuer_id']);action=cmd['command_type'];target=cmd['target_id']
    check(actor is not None and action in actor['capabilities'],'AUTHORITY_DENIED')
    if target=='simulator':
        check(actor['kind']=='IOC' and action in ('ACTIVATE_FALLBACK','RESTORE_DEFAULT','INSPECT_TARGET'),'AUTHORITY_DENIED');return 'GLOBAL'
    spec=p['targets'].get(target);check(spec is not None,'UNKNOWN_TARGET');check(spec['zone'] in actor['zones'],'OUTSIDE_JURISDICTION')
    check(action in (LANE_COMMANDS if spec['kind']=='LANE' else SIGNAL_COMMANDS),'CAPABILITY_TARGET_MISMATCH');return spec['kind']


def can_restore(p,issuer,owner):
    if issuer==owner:return True
    while owner in p['actors'] and p['actors'][owner]['parent_id'] is not None:
        owner=p['actors'][owner]['parent_id']
        if issuer==owner:return True
    return False


def payload(cmd,p):
    a=cmd['command_type'];x=cmd['payload'];c=p['constraints']
    expected={'SET_SPEED_LIMIT':{'speed_mps','lease_ms'},'RESTRICT_LANE':{'disallow','lease_ms'},'CLOSE_LANE':{'lease_ms'},'REQUEST_SIGNAL_PHASE':{'phase_index','lease_ms'},'SET_SIGNAL_TIMING':{'total_green_s','lease_ms'}}.get(a,set())
    check(set(x)==expected,'INVALID_CONTROL_PAYLOAD')
    if 'lease_ms' in x:check(type(x['lease_ms']) is int and 1000<=x['lease_ms']<=c['max_lease_ms'],'INVALID_LEASE')
    if 'speed_mps' in x:check(number(x['speed_mps']) and c['min_speed_mps']<=x['speed_mps']<=c['max_speed_mps'],'SPEED_OUT_OF_BOUNDS')
    if 'disallow' in x:unique_list(x['disallow'],CLASSES,4)
    if 'phase_index' in x:check(type(x['phase_index']) is int and 0<=x['phase_index']<128,'INVALID_PHASE')
    if 'total_green_s' in x:check(number(x['total_green_s']) and c['min_green_s']<=x['total_green_s']<=c['max_green_s'],'GREEN_OUT_OF_BOUNDS')
    return x


def policy_from_registry(rows,actor_ids,targets,map_identity,constraints):
    """Operator-approved export; Registry config is not a live mutable Simulator DB.
    Disabled/unknown actors cannot be provisioned; delegation is frozen for the session.
    """
    check(isinstance(rows,list) and len(rows)<=1024,'INVALID_REGISTRY')
    by_id={r['id']:r for r in rows};check(len(by_id)==len(rows),'DUPLICATE_REGISTRY_ID')
    unique_list(actor_ids,set(by_id),64)
    check(isinstance(targets,dict) and targets and all(isinstance(v,dict) and 'zone' in v for v in targets.values()),'INVALID_TARGETS')
    zones={v['zone'] for v in targets.values()};actors={}
    for name in actor_ids:
        row=by_id[name];check(row['availability']=='AVAILABLE','ACTOR_UNAVAILABLE')
        assigned=sorted(zones) if row['kind']=='IOC' else [row['zone_id']]
        for z in assigned:
            check(z in by_id and by_id[z]['kind']=='ZONE' and by_id[z]['availability']=='AVAILABLE','ZONE_UNAVAILABLE')
        actors[name]={'kind':row['kind'],'parent_id':row['parent_id'],'zones':assigned,'capabilities':row['capabilities']}
    p={'schema_version':1,'map':{k:map_identity[k] for k in MAP_KEYS},'actors':actors,'targets':targets,'constraints':constraints}
    validate_policy(p)
    root=next(name for name,a in actors.items() if a['kind']=='IOC')
    check(all(by_id[z]['parent_id']==root for z in zones),'ZONE_OUTSIDE_IOC')
    return p
