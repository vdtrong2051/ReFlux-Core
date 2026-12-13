"""Transactional event control from owner, preserving native class permissions."""
from .common import need
class EventEngine:
    def __init__(self,conn,plan,arm):
        self.conn=conn;self.plan=plan;self.arm=arm;self.phase='WAITING' if arm=='event' else 'BASELINE';self.original={a['lane_id']:self.read(a['lane_id']) for a in plan['actions']};self.active_s=None;self.restored_s=None;self.last=-1;self.audit=[]
        for a in plan['actions']:
            need(a['kind'] in ('speed_cap','class_close'),'unknown event action')
            if a['kind']=='speed_cap':need(0<a['speed_mps']<self.original[a['lane_id']]['speed_mps'],'invalid speed cap')
    def read(self,id):
        c=self.conn.lane
        return dict(speed_mps=c.getMaxSpeed(id),allowed=sorted(c.getAllowed(id)),disallowed=sorted(c.getDisallowed(id)))
    @staticmethod
    def same(a,b):
        return abs(a['speed_mps']-b['speed_mps'])<.002 and a['allowed']==b['allowed'] and a['disallowed']==b['disallowed']
    def restore(self,now):
        c=self.conn.lane
        for a in self.plan['actions']:
            id=a['lane_id'];s=self.original[id]
            if a['kind']=='speed_cap':c.setMaxSpeed(id,s['speed_mps'])
            elif s['allowed']:c.setAllowed(id,s['allowed'])
            else:c.setDisallowed(id,s['disallowed'])
            need(self.same(self.read(id),s),'event restore readback');self.audit.append(dict(at_s=now,operation='RESTORE',lane_id=id,native=self.read(id)))
        self.phase='RESTORED';self.restored_s=now
    def advance(self,now):
        now=round(float(now),3);need(now>=self.last,'event clock regression');self.last=now
        if self.arm!='event':return
        if self.phase in ('WAITING','DRAINING') and now>=self.plan['start_s']:
            need(now<self.plan['end_s'],'event activation missed window')
            c=self.conn.lane
            if any(a['kind']=='class_close' and c.getLastStepVehicleNumber(a['lane_id'])>0 for a in self.plan['actions']):
                self.phase='DRAINING';return
            try:
                for a in self.plan['actions']:
                    id=a['lane_id'];need(self.same(self.read(id),self.original[id]),'native target drift')
                    if a['kind']=='speed_cap':
                        c.setMaxSpeed(id,a['speed_mps']);need(abs(c.getMaxSpeed(id)-a['speed_mps'])<.002,'speed readback')
                    else:
                        c.setDisallowed(id,sorted(set(self.original[id]['disallowed'])|set(a['classes'])))
                        need(set(a['classes'])<=set(c.getDisallowed(id)),'closure readback')
                    self.audit.append(dict(at_s=now,operation='APPLY',lane_id=id,native=self.read(id)))
                self.active_s=now;self.phase='ACTIVE'
            except BaseException:self.restore(now);raise
        if self.phase=='ACTIVE' and now>=self.plan['end_s']:self.restore(now)
    def view(self):return dict(case=self.plan['case'],arm=self.arm,phase=self.phase,start_s=self.plan['start_s'],end_s=self.plan['end_s'],active_s=self.active_s,restored_s=self.restored_s,lanes=list(self.original))
    def report(self):return dict(**self.view(),audit=self.audit,original=self.original,planned_diverted=0)
