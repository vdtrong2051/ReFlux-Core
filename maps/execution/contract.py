"""Fixed B4 core contract; integration backlog never counts as PASS."""
GROUPS={
 'T01':'Source Integrity','T02':'Road Geometry','T03':'Junction Geometry',
 'T04':'Roundabout','T05':'Structure','T06':'Lane Semantics','T07':'Native Network',
 'T08':'Scene','T09':'Simulation','T10':'Preservation'}
BACKLOG=['full historical device remap','all stress profiles','full event/readback','GPU optimization','soak test','full browser synchronization']
def contract():return {'schema':1,'groups':GROUPS,'purpose':'correct modeled geometry/topology/access/movements and executable SUMO','integration_backlog':[{'item':s,'status':'DEFERRED','counts_as_pass':False} for s in BACKLOG],'geometry_thresholds':'existing domain checks unchanged; geometry work belongs to ST-C'}
def evaluate(results):
    if set(results)!=set(GROUPS):raise ValueError('B4 requires exactly T01 through T10')
    valid={'PASS','FAIL','INTERRUPTED','NOT_RUN','BLOCKED'}
    if any(r.get('status') not in valid for r in results.values()):raise ValueError('invalid core gate status')
    return {'groups':results,'core_accepted':all(r['status']=='PASS' for r in results.values()),'integration_backlog':contract()['integration_backlog']}
