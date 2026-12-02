"""Fail-closed comparisons between UI and authoritative per-tick state."""
from .live import CATALOG

def validate_live(ui,trace,types,mode):
    if set(types)!=set(CATALOG):raise ValueError('actual SUMO four vehicle classes missing')
    observed=ui.get('signal_samples',{})
    if len(observed)<10:raise ValueError('insufficient live signal samples')
    for tick,states in observed.items():
        if str(tick) not in trace or states!=trace[str(tick)]:raise ValueError('signal renderer/state mismatch at '+str(tick))
    if set(ui.get('rendered_types',[]))!=set(CATALOG):raise ValueError('renderer class evidence missing')
    if ui.get('signal_mismatches',1)!=0:raise ValueError('signal mapping invalid')
    if mode=='bench' and not ui.get('world_stats',{}).get('buildings')==100:raise ValueError('benchmark not full city')


def validate_checkpoint(report):
    import math
    def require(ok,msg):
        if not ok:raise ValueError(msg)
    require(report.get('status')=='PASS','runtime report not PASS')
    require(all(report.get(k,{}).get('status')=='PASS' for k in ('smoke','urban','headless')),'old or incomplete runtime gate')
    head=report['headless'];world=head.get('world_hash')
    require(bool(world) and report['urban'].get('world_stats',{}).get('world_hash')==world,'world hash mismatch')
    require(head.get('ticks')==1800 and set(head.get('vehicle_types',[]))==set(CATALOG) and head.get('elevated_vehicle_count',0)>0,'headless mixed world incomplete')
    expected=(200,500,1000)
    for key in ('benchmarks','preflights'):
        require(tuple(r.get('expected') for r in report.get(key,[]))==expected,'missing required urban '+key)
    for b,p in zip(report['benchmarks'],report['preflights']):
        n=b['expected']
        require(p.get('status')=='PASS' and p.get('ticks')==600 and p.get('min_steady')==n and p.get('max_active')==n and p.get('exit_code')==0,'invalid load preflight')
        require(b.get('world_hash')==world and set(b.get('vehicle_types',[]))==set(CATALOG),'benchmark world/classes mismatch')
        for k,lo,hi in [('fps_median',30,10000),('p95_frame_ms',0,50),('p95_latency_ms',0,250),('drop_pct',0,5),('p95_step_ms',0,100),('duration_ms',58000,63000)]:
            v=b.get(k);require(type(v) in (int,float) and math.isfinite(v) and lo<=v<=hi,'benchmark metric '+k)
        for k in ('overview','close'):
            row=b.get(k,{});require(row.get('fps_median',0)>=30 and 0<row.get('p95_frame_ms',1000)<=50,'camera performance '+k)
        require(all(b.get('lod_seen',{}).get(k,0)>0 for k in ('near','far')),'LOD paths missing')
