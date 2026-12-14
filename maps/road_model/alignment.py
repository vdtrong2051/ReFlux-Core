"""A05/A06 parametric curves. Work in a local metric frame, never in mesh space."""
from dataclasses import dataclass
import math
import numpy as np
from scipy.interpolate import CubicSpline, CubicHermiteSpline, splprep, splev
from scipy.optimize import least_squares
from shapely.geometry import LineString, Polygon
from shapely import hausdorff_distance

@dataclass
class Curve:
    kind: str
    knots: np.ndarray
    evaluate: object
    derivative: object
    periodic: bool=False
    error_m: float=0.
    source: np.ndarray|None=None

def clean(points):
    p=np.asarray(points,dtype=float)
    if p.ndim!=2 or p.shape[1]!=2 or not np.isfinite(p).all() or len(p)<2:
        raise ValueError("invalid points")
    p=p[np.r_[True,np.linalg.norm(np.diff(p,axis=0),axis=1)>1e-7]]
    if len(p)<2:raise ValueError("zero-length alignment")
    return p

def norm(v):
    n=np.linalg.norm(v,axis=-1,keepdims=True)
    if np.any(n<1e-10):raise ValueError("singular tangent")
    return v/n

def fit_open(points):
    p=clean(points)
    length=np.linalg.norm(np.diff(p,axis=0),axis=1)
    s=np.r_[0,np.cumsum(length)]
    delta=p[-1]-p[0];ln=np.linalg.norm(delta)
    if ln>0 and np.max(np.abs((delta[0]*(p[:,1]-p[0,1])-delta[1]*(p[:,0]-p[0,0]))/ln))<1e-7 and abs(ln-s[-1])<1e-7:
        return Curve("line",np.array([0.,ln]),lambda t:p[0]+np.asarray(t)[...,None]*delta/ln,
                     lambda t:np.broadcast_to(delta/ln,np.shape(t)+(2,)).copy(),source=p)
    sec=np.diff(p,axis=0)/length[:,None]
    m=np.vstack((sec[0],(sec[:-1]+sec[1:])/2,sec[-1]))
    if np.any(np.linalg.norm(m,axis=1)<1e-7):raise ValueError("180 degree source reversal")
    # Non-unit derivatives reduce overshoot at sharply changing headings.
    spl=CubicHermiteSpline(s,p,m,axis=0)
    return Curve("cubic_hermite",s,spl,spl.derivative(),source=p)

def sample_curve(curve,max_error=.05,max_turn_deg=6,max_depth=18):
    """Adaptive chord-error sampling, retaining all semantic knot stations."""
    ts=[float(curve.knots[0])]; ps=[np.asarray(curve.evaluate(ts[0]))]
    # A cubic may have zero midpoint error at inflection; test thirds as well.
    def visit(a,b,pa,pb,depth):
        tt=a+(b-a)*np.array([.25,.5,.75])
        q=curve.evaluate(tt)
        line=pa+(pb-pa)*np.array([.25,.5,.75])[:,None]
        err=float(np.max(np.linalg.norm(q-line,axis=1)))
        tang=norm(curve.derivative(np.r_[a,tt,b]))
        turn=np.min(np.sum(tang[:-1]*tang[1:],axis=1))
        if err<=max_error and turn>=math.cos(math.radians(max_turn_deg)):
            ts.append(b);ps.append(pb);return
        if depth>=max_depth:raise ValueError("adaptive curve did not converge")
        m=(a+b)/2;pm=curve.evaluate(m)
        visit(a,m,pa,pm,depth+1);visit(m,b,pm,pb,depth+1)
    for a,b in zip(curve.knots,curve.knots[1:]):
        visit(float(a),float(b),np.asarray(curve.evaluate(a)),np.asarray(curve.evaluate(b)),0)
    if curve.periodic:ps[-1]=ps[0].copy()
    return np.asarray(ts),np.asarray(ps)

def _ellipse(q,center,axes,angle,kind):
    co,si=np.cos(angle),np.sin(angle)
    rot=np.array([[co,-si],[si,co]])
    local=(q-center)@rot
    theta=np.unwrap(np.arctan2(local[:,1]/axes[1],local[:,0]/axes[0]))
    sign=np.sign(theta[-1]-theta[0])
    if sign==0 or abs(abs(theta[-1]-theta[0])-2*np.pi)>1e-5 or np.any(sign*np.diff(theta)<=1e-8):
        return None
    u=(theta-theta[0])*sign
    def ev(t):
        a=theta[0]+sign*np.asarray(t)
        return np.stack((axes[0]*np.cos(a),axes[1]*np.sin(a)),axis=-1)@rot.T+center
    def der(t):
        a=theta[0]+sign*np.asarray(t)
        return sign*np.stack((-axes[0]*np.sin(a),axes[1]*np.cos(a)),axis=-1)@rot.T
    return Curve(kind,u,ev,der,True,float(np.max(np.linalg.norm(ev(u)-q,axis=1))),q)

def _candidates(q):
    center=q[:-1].mean(axis=0);p=q-center
    a=np.c_[2*p[:-1],np.ones(len(p)-1)]
    x=np.linalg.lstsq(a,np.sum(p[:-1]**2,axis=1),rcond=None)[0]
    r2=x[2]+np.sum(x[:2]**2)
    if r2>0:
        r=np.sqrt(r2)
        c=_ellipse(q,center+x[:2],np.array([r,r]),0.,"circle")
        if c is not None:yield c
    # Fit ellipse in centered coordinates; bounded axes prevent degeneracy.
    _,sv,v=np.linalg.svd(p[:-1],full_matrices=False)
    scale=max(1.,np.max(np.linalg.norm(p,axis=1)))
    guess=np.r_[0.,0.,np.clip(sv/np.sqrt(len(p)-1)*np.sqrt(2),.2,scale*3),np.arctan2(v[0,1],v[0,0])]
    def residual(x):
        co,si=np.cos(x[4]),np.sin(x[4]);rot=np.array([[co,-si],[si,co]])
        z=(p[:-1]-x[:2])@rot
        return (np.sqrt(np.sum((z/x[2:4])**2,axis=1))-1)*min(x[2:4])
    opt=least_squares(residual,guess,bounds=([-scale,-scale,.15,.15,-4*np.pi],[scale,scale,scale*4,scale*4,4*np.pi]),max_nfev=150)
    if opt.success:
        c=_ellipse(q,center+opt.x[:2],opt.x[2:4],opt.x[4],"ellipse")
        if c is not None:yield c
    s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q,axis=0),axis=1))]
    sp=CubicSpline(s,q,bc_type="periodic",axis=0)
    yield Curve("periodic_cubic",s,sp,sp.derivative(),True,0.,q)
    # Smooth only the source alignment, not triangles. Limit deviation below.
    u=s/s[-1]
    for err in (.15,.3,.5,.75,1.0,1.5,2.0):
        try:
            tck,_=splprep((q-center).T,u=u,s=len(q)*err**2,per=True,k=3)
        except (ValueError,TypeError):continue
        ev=lambda t,tck=tck:np.stack(splev(t,tck),axis=-1)+center
        der=lambda t,tck=tck:np.stack(splev(t,tck,der=1),axis=-1)
        yield Curve("periodic_bspline",u,ev,der,True,float(np.max(np.linalg.norm(ev(u)-q,axis=1))),q)

def fit_ring(points,width,max_source_error=None):
    q=clean(points)
    if len(q)<5 or np.linalg.norm(q[0]-q[-1])>1e-7:raise ValueError("ring not closed")
    source=Polygon(q)
    if not source.is_valid or source.area<=0:raise ValueError("invalid source ring")
    radius=math.sqrt(source.area/math.pi)
    # Model accuracy rather than surveyed dimensions: explicit and fixed.
    bound=max(.15,min(1.5,radius*.08)) if max_source_error is None else max_source_error
    reasons=[]
    from .surfaces import ring_surface
    for c in _candidates(q):
        if c.error_m>bound:continue
        try:
            ring=ring_surface(c,width)
            t,xy=sample_curve(c)
            # Check the sampled curve against source polygon boundary; chord
            # deviation includes original coarse sampling, separately reported.
            c.error_m=max(c.error_m,float(hausdorff_distance(LineString(xy),LineString(q))))
            if c.error_m>bound:raise ValueError("source deviation exceeds bound")
            if not ring.is_valid:raise ValueError("invalid ring")
            return c
        except ValueError as e:reasons.append(c.kind+":"+str(e))
    raise ValueError("no feasible periodic alignment within source bound "+str(reasons))

def fit_fillet(points,max_source_error=1.5):
    """Piecewise line/circular arc with G1 joins and source-based trim.
    No mesh operations; radius/width feasibility must be checked at cross-section stage.
    """
    p=clean(points)
    if max_source_error<=0:raise ValueError("invalid source deviation bound")
    lengths=np.linalg.norm(np.diff(p,axis=0),axis=1);directions=np.diff(p,axis=0)/lengths[:,None]
    pieces=[]
    def line(a,b):
        d=b-a;ln=float(np.linalg.norm(d))
        if ln>1e-8:pieces.append(("line",ln,a.copy(),d/ln,None))
    prev=p[0]
    for i in range(1,len(p)-1):
        u,v=directions[i-1],directions[i]
        turn=math.atan2(float(u[0]*v[1]-u[1]*v[0]),float(u@v))
        a=abs(turn)
        if a<1e-8:continue
        if a>=math.pi-1e-5:raise ValueError("source reversal requires topology review")
        # Vertex-to-arc distance: r*(sec(theta/2)-1).
        # Limit each trim to < half both adjacent edges to prevent overlap.
        t=math.tan(a/2);sec=1/math.cos(a/2)
        d=min(.45*lengths[i-1],.45*lengths[i],.95*max_source_error*t/max(sec-1,1e-12))
        r=d/t
        A=p[i]-d*u;B=p[i]+d*v;sign=1 if turn>0 else -1
        center=A+sign*r*np.array([-u[1],u[0]])
        ang=math.atan2(A[1]-center[1],A[0]-center[0])
        end=center+r*np.array([math.cos(ang+turn),math.sin(ang+turn)])
        if np.linalg.norm(end-B)>1e-6:raise ValueError("fillet endpoint mismatch")
        line(prev,A);pieces.append(("arc",r*a,center,np.array([r,ang,sign]),None));prev=B
    line(prev,p[-1])
    if not pieces:raise ValueError("empty fillet")
    knots=np.r_[0,np.cumsum([x[1] for x in pieces])]
    def sample(t,der=False):
        x=np.asarray(t,dtype=float);shape=x.shape;flat=x.reshape(-1)
        idx=np.clip(np.searchsorted(knots,flat,side="right")-1,0,len(pieces)-1)
        out=np.empty((len(flat),2))
        for i in np.unique(idx):
            mask=idx==i;d=flat[mask]-knots[i]
            typ,ln,o,z,_=pieces[i]
            if typ=="line":out[mask]=z if der else o+d[:,None]*z
            else:
                r,ang,sign=z;ang=ang+sign*d/r
                out[mask]=sign*np.c_[-np.sin(ang),np.cos(ang)] if der else o+r*np.c_[np.cos(ang),np.sin(ang)]
        return out.reshape(shape+(2,))
    return Curve("line_arc_fillet",knots,lambda t:sample(t),lambda t:sample(t,True),source=p)

def fit_open_checked(points,max_source_error=1.5):
    q=clean(points);source=LineString(q);errors=[]
    closed=np.linalg.norm(q[0]-q[-1])<=1e-7
    methods=(lambda p:fit_closed_fillet(p,max_source_error),) if closed else (fit_open,lambda p:fit_fillet(p,max_source_error))
    for method in methods:
        try:
            c=method(q);t,xy=sample_curve(c);line=LineString(xy)
            if not line.is_simple:raise ValueError("non-simple alignment")
            if not closed and not np.allclose(xy[[0,-1]],q[[0,-1]],atol=1e-7,rtol=0):raise ValueError("endpoint drift")
            c.error_m=float(line.hausdorff_distance(source))
            if c.error_m>max_source_error:raise ValueError("source deviation %.3f"%c.error_m)
            return c,t,xy
        except ValueError as e:errors.append(str(e))
    raise ValueError("; ".join(errors))

def fit_closed_fillet(points,max_source_error=1.5):
    q=clean(points)
    if len(q)<4 or not np.allclose(q[0],q[-1],atol=1e-7,rtol=0):
        raise ValueError("not a closed source chain")
    if not Polygon(q).is_valid:raise ValueError("source loop self-intersects")
    # Place seam in the longest straight source chord, not at a corner.
    k=int(np.argmax(np.linalg.norm(np.diff(q,axis=0),axis=1)))
    mid=(q[k]+q[k+1])/2
    order=np.r_[np.arange(k+1,len(q)-1),np.arange(0,k+1)]
    rotated=np.vstack((mid,q[order],mid))
    c=fit_fillet(rotated,max_source_error)
    c.periodic=True;c.kind="closed_line_arc_fillet";c.source=q
    a,b=c.derivative(c.knots[0]),c.derivative(c.knots[-1])
    if np.linalg.norm(norm(a)-norm(b))>1e-7:raise ValueError("closed seam tangent mismatch")
    return c
