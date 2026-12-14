"""A08 shared port geometry. Tangent points outward from a junction."""
from dataclasses import dataclass
import numpy as np
from .alignment import norm

@dataclass(frozen=True)
class Port:
    id: str
    center: tuple
    tangent: tuple
    width: float
    @property
    def boundary(self):
        t=norm(np.asarray(self.tangent,dtype=float));n=np.array([-t[1],t[0],0.])
        c=np.asarray(self.center,dtype=float)
        if c.shape!=(3,) or self.width<=0:raise ValueError("invalid port")
        return np.stack((c-self.width/2*n,c+self.width/2*n))
