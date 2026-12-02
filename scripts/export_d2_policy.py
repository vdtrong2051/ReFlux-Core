"""Export an owner-reviewed immutable policy from the existing Command Center Registry.
No automatic grants, no writes to Simulator or DB. Stop and restart to enable it.
"""
import argparse,json,sys
from pathlib import Path
from urllib.request import build_opener,ProxyHandler
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from shared.contracts.control_v1 import policy_from_registry,policy_hash

def main():
    p=argparse.ArgumentParser();p.add_argument('--spec',type=Path,required=True,help='JSON actor_ids, targets, constraints');p.add_argument('--output',type=Path,required=True);p.add_argument('--port',type=int,default=8767);a=p.parse_args()
    out=a.output.resolve();assert not out.is_relative_to(ROOT) and not out.exists(),'use a new external policy draft path';assert 1024<=a.port<=65535
    spec=json.loads(a.spec.read_text(encoding='utf-8'));assert set(spec)=={'actor_ids','targets','constraints'}
    opener=build_opener(ProxyHandler({}))
    def get(path):
        with opener.open(f'http://127.0.0.1:{a.port}'+path,timeout=5) as response:return json.load(response)
    rows=get('/api/v1/registry');map_=get('/api/v1/map');assert map_['map'] is not None and map_['status']['state'] in ('Connected','Running','Paused'),'valid current map required'
    m=map_['map'];lanes={x['lane_id'] for x in m['canonical']['lanes']};signals={x['tls'] for x in m['signal_heads']}
    assert all(t in (lanes if v['kind']=='LANE' else signals) for t,v in spec['targets'].items()),'target absent from canonical map'
    policy=policy_from_registry(rows,spec['actor_ids'],spec['targets'],m,spec['constraints']);out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf-8') as f:json.dump(policy,f,indent=2,ensure_ascii=False)
    print(json.dumps({'status':'DRAFT','policy_sha256':policy_hash(policy),'path':str(out),'next':'Review, then copy as runtime-home/d2-policy.json and restart ReFlux.'},ensure_ascii=False))
if __name__=='__main__':main()
