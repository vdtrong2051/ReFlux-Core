"""Close local pavement seams along explicit native lane movements."""
from collections import defaultdict
import math

import numpy as np
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point, Polygon


def port_join(before, after, width):
    """Return the swept join at two flat lane ends without extending the arms."""
    a, b = before[-1][:2], after[0][:2]
    if math.dist(a, b) > width:
        return None
    radius = width / 2
    left, right = LineString([p[:2] for p in before]), LineString([p[:2] for p in after])
    guide = [left.interpolate(max(0, left.length-radius)).coords[0], a, b,
             right.interpolate(radius).coords[0]]
    if len(set(map(tuple, guide))) < 2:
        return None
    return LineString(guide).buffer(radius, cap_style='flat', join_style='round').intersection(
        LineString([a,b]).buffer(radius) if tuple(a) != tuple(b) else Point(a).buffer(radius))


def close_port_seams(geo, domains, ring_edges, grid):
    lanes = {lane['id']: lane for lane in geo['lanes']}
    indexed = {(lane['edge'], str(lane['index'])): lane for lane in lanes.values()}
    levels = defaultdict(list)
    for _, z, geom in domains:
        levels[z].append(geom)
    trees = {z: STRtree(shapes) for z, shapes in levels.items()}
    seen = set()
    for connection in geo['connections']:
        source = indexed[(connection['from'], str(connection['fromLane']))]
        target = lanes[connection['via']] if connection.get('via') else indexed[(connection['to'], str(connection['toLane']))]
        key = (source['id'], target['id'])
        if key in seen:
            continue
        seen.add(key)
        a, b = source['shape_xyz_m'], target['shape_xyz_m']
        if len(a) < 2 or len(b) < 2:
            continue
        level = a[-1][2]
        if level not in trees or any(abs(p[2]-level) > 1e-7 for p in (*a,*b)):
            continue
        ring = connection['from'] in ring_edges or connection['to'] in ring_edges
        if not ring and math.dist(a[-1][:2], b[0][:2]) < 2*grid:
            continue
        width = min(source['width_m'], target['width_m'])
        join = port_join(a,b,width)
        if join is None or join.is_empty:
            continue
        nearby = trees[level].query(join, predicate='intersects')
        if not len(nearby):
            continue
        # Measure the defect against the actual published partition inputs.
        # Reject numerical seams and preserve intact approaches verbatim.
        present = union_all([levels[level][i].intersection(join) for i in nearby])
        missing = join.difference(present)
        if missing.area > grid*width and not present.is_empty:
            yield key, level, join, missing.area


def shoulder_taper(approach, movement, width, shoulder, side):
    """Continue a terminating outer edge along the surviving curved lane."""
    arm = LineString([p[:2] for p in approach])
    if arm.length == 0 or len(movement) < 2:
        return None
    port = min(width/2,arm.length)
    origin = arm.interpolate(arm.length-port).coords[0]
    path = LineString([origin,approach[-1][:2],*(p[:2] for p in movement)])
    finish = min(path.length,port+max(2*shoulder,2*width))
    if finish <= port+width/2:
        return None
    stations = np.unique(np.r_[np.linspace(0,finish,max(8,int(finish/.25))),port])
    centers = np.array([path.interpolate(s).coords[0] for s in stations])
    tangent = np.array([np.subtract(path.interpolate(min(path.length,s+.15)).coords[0],
                                    path.interpolate(max(0,s-.15)).coords[0]) for s in stations])
    magnitude = np.linalg.norm(tangent,axis=1)
    if np.any(magnitude < 1e-7):
        return None
    normal = side*np.column_stack((-tangent[:,1],tangent[:,0]))/magnitude[:,None]
    u = np.clip((stations-port)/(finish-port),0,1)
    inner = centers+normal*(width/2-.01)
    outer = centers+normal*(width/2+shoulder*(1-u*u*(3-2*u)))[:,None]
    patch = Polygon(np.r_[outer,inner[::-1]])
    return patch if patch.is_valid and not patch.is_empty else None


def preserves_land_connections(land, fill, area_tolerance):
    """Keep each existing land component continuous across the repair."""
    parts = getattr(land, 'geoms', (land,))
    for part in parts:
        remainder = part.difference(fill)
        if sum(p.area > area_tolerance for p in getattr(remainder,'geoms',(remainder,)))>1:
            return False
    return True


def roundabout_shoulders(geo, domains, ring_edges, grid):
    lanes = {lane['id']:lane for lane in geo['lanes']}
    by_edge = defaultdict(dict)
    links = {}
    normal = {True:defaultdict(list),False:defaultdict(list)}
    levels = defaultdict(list)
    for _, level, polygon in domains:
        levels[level].append(polygon)
    trees = {level:STRtree(polygons) for level,polygons in levels.items()}
    for lane in lanes.values():
        by_edge[lane['edge']][int(lane['index'])] = lane
    for c in geo['connections']:
        if c['from'].startswith(':'):
            links[c['from'],str(c['fromLane']),c['to'],str(c['toLane'])] = c
        else:
            normal[True][c['from']].append(c)
            normal[False][c['to']].append(c)
    for entering, approaches in normal.items():
        arm, other = ('from','to') if entering else ('to','from')
        for edge, connections in approaches.items():
            if edge in ring_edges or len(by_edge[edge])<2:
                continue
            indices = {int(c[arm+'Lane']) for c in connections}
            for extreme, sign in ((min,-1),(max,1)):
                index = extreme(indices)
                inactive = [l for i,l in by_edge[edge].items() if sign*(i-index)>0]
                candidates = [c for c in connections if int(c[arm+'Lane'])==index]
                if not inactive or len(candidates)!=1 or candidates[0][other] not in ring_edges:
                    continue
                c = candidates[0]
                via = c.get('via')
                movement = []
                while via:
                    lane = lanes[via]
                    movement.extend(lane['shape_xyz_m'])
                    link = links.get((lane['edge'],str(lane['index']),c['to'],str(c['toLane'])))
                    via = link.get('via') if link else None
                lane = by_edge[edge][index]
                points = lane['shape_xyz_m']
                if not entering:
                    points,movement = points[::-1],movement[::-1]
                level = points[-1][2]
                if len(points)<2 or any(abs(p[2]-level)>1e-7 for p in (*points,*movement)):
                    continue
                widths = sum(float(l['width_m']) for l in inactive)
                width = float(lane['width_m'])
                domain = shoulder_taper(points,movement,width,widths,sign if entering else -sign)
                if domain is None or level not in trees:
                    continue
                halo = domain.buffer(width)
                nearby = trees[level].query(halo,predicate='intersects')
                present = union_all([levels[level][i].intersection(halo) for i in nearby])
                missing = domain.difference(present)
                if missing.area <= grid*width:
                    continue
                land = halo.difference(present)
                if not preserves_land_connections(land,domain,grid*width):
                    continue
                # Fillet the join with the existing pavement at the end of
                # the new shoulder. Restrict the fillet to the changed outline.
                joined = union_all([present,domain])
                for radius in (width/3,width/6,width/12):
                    fillet = joined.buffer(radius).buffer(-radius).intersection(missing.buffer(2*radius))
                    if preserves_land_connections(land,union_all([domain,fillet]),grid*width):
                        domain = union_all([domain,fillet])
                        break
                yield lane['id'],level,domain
