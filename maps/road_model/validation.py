"""Fail-closed semantic surface checks; no mesh healing."""
from shapely import STRtree
def check_partition(rows):
    polys=[r[2] for r in rows]
    if any(not p.is_valid or p.area<=0 for p in polys):raise ValueError("invalid surface")
    tree=STRtree(polys)
    for i,j in tree.query(polys,predicate="intersects").T:
        if i>=j or rows[i][1]!=rows[j][1]:continue
        if polys[i].intersection(polys[j]).area>1e-7:
            raise ValueError(f"same-grade overlap {rows[i][0]} {rows[j][0]}")
    return len(rows)
